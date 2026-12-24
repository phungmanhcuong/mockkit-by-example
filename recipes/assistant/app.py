"""A shop assistant: a model on Amazon Bedrock that may look up an order and pay money back.

The model chooses the tools and their input, and a customer can talk it into anything. So the rules are here
and not in the prompt: whose order it is, how much may be paid back, and how often the model may ask.
"""

import json
import os
from collections.abc import Callable
from functools import cache
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.config import Config
from botocore.exceptions import ClientError, ReadTimeoutError

SYSTEM = "You help customers of a kettle shop. Use the tools for facts about orders. Never guess."
MAX_TURNS = 5  # calls of the model for one message of the customer
SPARE_MS = 25_000  # no new call of the model with less time left
REFUND_LIMIT = 5_000  # cents; more than that is for a person
KEEP = 20  # messages of a conversation the model gets to see
SORRY = "Sorry, I cannot answer that now. A colleague will write to you."


class Refused(Exception):
    """A tool says no. The model reads why, and can explain it to the customer."""


@cache
def model() -> Any:
    return boto3.client("bedrock-runtime", config=Config(read_timeout=20, retries={"total_max_attempts": 3}))


@cache
def table(variable: str) -> Any:
    return boto3.resource("dynamodb").Table(os.environ[variable])


def find(customer: str, order_id: Any) -> dict[str, Any]:
    order = table("ORDERS_TABLE").get_item(Key={"pk": str(order_id)}, ConsistentRead=True).get("Item")
    if order is None or order["customer"] != customer:  # one answer for both: it must not tell which
        raise Refused("this customer has no such order")
    return dict(order)


def order_status(customer: str, args: dict[str, Any]) -> dict[str, Any]:
    order = find(customer, args["order_id"])
    return {k: int(v) if k == "cents" else v for k, v in order.items() if k in ("pk", "status", "cents")}


def refund(customer: str, args: dict[str, Any]) -> dict[str, Any]:
    order, reason = find(customer, args["order_id"]), str(args["reason"])[:200]
    if order["cents"] > REFUND_LIMIT:
        note = {"order_id": order["pk"], "cents": int(order["cents"]), "reason": reason}
        boto3.client("sqs").send_message(QueueUrl=os.environ["APPROVALS_QUEUE"], MessageBody=json.dumps(note))
        return {"result": "a colleague decides within a day"}
    orders = table("ORDERS_TABLE")
    try:
        orders.update_item(
            Key={"pk": order["pk"]},
            UpdateExpression="SET #s = :refunded, reason = :why",
            ConditionExpression=Attr("status").eq("DELIVERED"),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":refunded": "REFUNDED", ":why": reason},
        )
    except orders.meta.client.exceptions.ConditionalCheckFailedException:
        raise Refused("only a delivered order can be refunded, and only once") from None
    return {"result": "refunded", "cents": int(order["cents"])}


TOOLS: dict[str, tuple[Callable[[str, dict[str, Any]], dict[str, Any]], str, list[str]]] = {
    "order_status": (order_status, "Status and price of an order", ["order_id"]),
    "refund": (refund, "Pay the price of a delivered order back", ["order_id", "reason"]),
}


def tool_config() -> dict[str, Any]:
    def spec(name: str, text: str, fields: list[str]) -> dict[str, Any]:
        schema = {"type": "object", "properties": {f: {"type": "string"} for f in fields}, "required": fields}
        return {"toolSpec": {"name": name, "description": text, "inputSchema": {"json": schema}}}

    return {"tools": [spec(name, text, fields) for name, (_, text, fields) in TOOLS.items()]}


def use(customer: str, call: dict[str, Any]) -> dict[str, Any]:
    """Run one tool. What goes wrong is told to the model, so that the conversation can go on."""
    try:
        if call["name"] not in TOOLS:
            raise Refused(f"there is no tool {call['name']}")
        tool, _, fields = TOOLS[call["name"]]
        if missing := [f for f in fields if not call["input"].get(f)]:
            raise Refused(f"missing: {', '.join(missing)}")
        content, status = tool(customer, call["input"]), "success"
    except Refused as e:
        content, status = {"error": str(e)}, "error"
    return {"toolResult": {"toolUseId": call["toolUseId"], "content": [{"json": content}], "status": status}}


def talk(customer: str, messages: list[dict[str, Any]], context: Any) -> str:
    """Let the model answer or use tools until it has an answer. `messages` grows with what was said."""
    for _ in range(MAX_TURNS):
        if context.get_remaining_time_in_millis() < SPARE_MS:
            break
        answer = model().converse(
            modelId=os.environ["MODEL_ID"],
            system=[{"text": SYSTEM}],
            messages=messages,
            toolConfig=tool_config(),
            inferenceConfig={"maxTokens": 800, "temperature": 0},
        )
        content = answer["output"]["message"]["content"]
        if answer["stopReason"] == "tool_use":
            calls = [part["toolUse"] for part in content if "toolUse" in part]
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": [use(customer, call) for call in calls]})
        elif answer["stopReason"] == "end_turn":
            return "".join(part.get("text", "") for part in content)
        else:  # max_tokens: half an answer; guardrail_intervened, content_filtered: none we want to show
            break
    return SORRY


def reply(status: int, **body: Any) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """POST /chats/{id}. The customer comes from the token API Gateway has checked, never from the text."""
    customer = event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"]
    text = json.loads(event.get("body") or "{}").get("message")
    if not isinstance(text, str) or not 0 < len(text) <= 2_000:
        return reply(400, error="message: 1 to 2000 characters")
    key = {"pk": f"{customer}#{event['pathParameters']['id']}"}
    chats = table("CHATS_TABLE")
    chat = chats.get_item(Key=key, ConsistentRead=True).get("Item", {"said": "[]", "version": 0})
    said = json.loads(chat["said"])
    try:
        # only words are kept: a tool's answer is old the next time, and a cut could part it from its question
        answer = talk(customer, [*said[-KEEP:], {"role": "user", "content": [{"text": text}]}], context)
    except (ClientError, ReadTimeoutError) as e:
        print(json.dumps({"error": type(e).__name__, "message": str(e)}))
        return reply(503, error="please try again")
    said += [
        {"role": "user", "content": [{"text": text}]},
        {"role": "assistant", "content": [{"text": answer}]},
    ]
    item = {**key, "said": json.dumps(said[-KEEP:]), "version": chat["version"] + 1}
    try:
        chats.put_item(
            Item=item, ConditionExpression=Attr("version").not_exists() | Attr("version").eq(chat["version"])
        )
    except chats.meta.client.exceptions.ConditionalCheckFailedException:
        return reply(409, error="another message of this chat was answered in the meantime")
    return reply(200, answer=answer)
