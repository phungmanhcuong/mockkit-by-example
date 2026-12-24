"""A chat over WebSockets: API Gateway keeps the connections, the function knows who is in which room.

A message goes to everybody in the room, at the same time. Some of them are gone without a word, which API
Gateway only says when it is asked to send. That must not keep the message from the others.
"""

import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

AT_ONCE = 10
DAY_S = (
    86_400  # API Gateway ends every connection after two hours; the table forgets what is left after a day
)
MAX_BYTES = 100_000  # API Gateway sends up to 128 KB

OK = {"statusCode": 200}


@cache
def table() -> Any:
    return boto3.resource("dynamodb").Table(os.environ["CONNECTIONS_TABLE"])


@cache
def gateway(url: str) -> Any:
    """One client for all threads: a client may be shared, making one in each thread may not."""
    retries = {"mode": "standard", "total_max_attempts": 3}
    return boto3.client(
        "apigatewaymanagementapi",
        endpoint_url=url,
        config=Config(max_pool_connections=AT_ONCE, retries=retries),
    )


def members(room: str) -> Iterator[dict[str, Any]]:
    """Everybody in the room. One answer of DynamoDB holds up to 1 MB, then there is another page."""
    more: dict[str, Any] = {}
    while True:
        page = table().query(IndexName="by-room", KeyConditionExpression=Key("room").eq(room), **more)
        yield from page["Items"]
        if "LastEvaluatedKey" not in page:
            return
        more = {"ExclusiveStartKey": page["LastEvaluatedKey"]}


def connect(event: dict[str, Any]) -> dict[str, Any]:
    asked, me = event.get("queryStringParameters") or {}, event["requestContext"]
    if not asked.get("room") or not asked.get("name"):
        return {"statusCode": 400}  # the connection is not made
    item = {"pk": me["connectionId"], "room": asked["room"][:50], "name": asked["name"][:50]}
    table().put_item(Item={**item, "expires": me["connectedAt"] // 1000 + DAY_S})
    return OK


def disconnect(event: dict[str, Any]) -> dict[str, Any]:
    table().delete_item(Key={"pk": event["requestContext"]["connectionId"]})
    return OK


def say(event: dict[str, Any]) -> dict[str, Any]:
    me = event["requestContext"]
    client = gateway(f"https://{me['domainName']}/{me['stage']}")

    def send(connection: str, **message: Any) -> str:
        try:
            client.post_to_connection(ConnectionId=connection, Data=json.dumps(message).encode())
            return "sent"
        except client.exceptions.GoneException:
            table().delete_item(Key={"pk": connection})
            return "gone"
        except ClientError as e:
            print(json.dumps({"connection": connection, "error": str(e)}))
            return "failed"

    try:
        text = json.loads(event["body"])["text"]
    except (ValueError, KeyError, TypeError):
        text = None
    if not isinstance(text, str) or not 0 < len(text.encode()) <= MAX_BYTES:
        send(me["connectionId"], error="a text, please")
        return OK
    sender = table().get_item(Key={"pk": me["connectionId"]}, ConsistentRead=True).get("Item")
    if sender is None:
        return {"statusCode": 403}
    message = {"from": sender["name"], "text": text, "id": me["messageId"]}
    others = [m["pk"] for m in members(sender["room"]) if m["pk"] != me["connectionId"]]
    with ThreadPoolExecutor(AT_ONCE) as pool:
        results = list(pool.map(lambda connection: send(connection, **message), others))
    counts = {result: results.count(result) for result in ("sent", "gone", "failed")}
    print(json.dumps({"room": sender["room"], **counts}))
    return OK


ROUTES = {"$connect": connect, "$disconnect": disconnect, "say": say}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    route = ROUTES.get(event["requestContext"]["routeKey"])
    return route(event) if route else {"statusCode": 404}
