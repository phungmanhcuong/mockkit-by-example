"""Books seats of a show: all of the wanted seats or none, held for ten minutes until they are paid.

Nothing is read first and written later. One DynamoDB transaction checks and writes everything, so two
customers can never get the same seat, and the reasons of a refused transaction say which seats are gone.
"""

import hashlib
import json
import os
import random
import time
from functools import cache
from typing import Any

import boto3
from botocore.exceptions import ClientError

HOLD_S = 600
SOLD = 9_999_999_999  # a time that never comes
MAX_SEATS = 8


class Busy(Exception):
    """Others write to the same seats at this moment."""


@cache
def db() -> Any:
    return boto3.resource("dynamodb").meta.client


def transact(items: list[dict[str, Any]]) -> list[str]:
    """[] when all was written. Else nothing was, and each item has a reason: "None" is not its fault."""
    client = db()
    for attempt in range(4):
        if attempt:
            time.sleep(random.uniform(0, 0.05 * 2**attempt))  # noqa: S311 - not all at the same time again
        try:
            client.transact_write_items(TransactItems=items)
            return []
        except client.exceptions.TransactionCanceledException as e:
            reasons = [r["Code"] for r in e.response["CancellationReasons"]]
            if "ConditionalCheckFailed" in reasons:
                return reasons
            if "TransactionConflict" not in reasons:
                raise
    raise Busy


def update(table: str, key: dict[str, str], expression: str, condition: str, **values: Any) -> dict[str, Any]:
    names = {
        f"#{n}": n for n in ("booking", "until", "state", "customer") if f"#{n}" in expression + condition
    }
    names |= {"#pk": "pk"} if "#pk" in condition else {}
    return {
        "Update": {
            "TableName": os.environ[table],
            "Key": key,
            "UpdateExpression": expression,
            "ConditionExpression": condition,
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": {f":{k}": v for k, v in values.items()},
        }
    }


def reply(status: int, body: Any) -> dict[str, Any]:
    headers = {"content-type": "application/json"} | ({"retry-after": "1"} if status == 503 else {})
    return {"statusCode": status, "headers": headers, "body": json.dumps(body, default=int)}


def find(booking_id: str) -> dict[str, Any]:
    answer = db().get_item(
        TableName=os.environ["BOOKINGS_TABLE"], Key={"pk": booking_id}, ConsistentRead=True
    )
    return dict(answer.get("Item", {}))


def view(booking: dict[str, Any]) -> dict[str, Any]:
    return {k: booking[k] for k in ("pk", "show", "seats", "state", "until")}


def book(customer: str, show: str, seats: list[str], key: str) -> dict[str, Any]:
    now = int(time.time())
    # the same request has the same id, so sending it twice cannot make a second booking
    booking_id = hashlib.sha256(json.dumps([customer, key]).encode()).hexdigest()[:20]
    booking = {"pk": booking_id, "customer": customer, "show": show, "seats": seats, "state": "HELD"}
    booking["until"] = now + HOLD_S  # type: ignore[assignment]
    put = {
        "TableName": os.environ["BOOKINGS_TABLE"],
        "Item": booking,
        "ConditionExpression": "attribute_not_exists(pk)",
    }
    free = "attribute_exists(#pk) AND (attribute_not_exists(#booking) OR #until < :now)"
    take = "SET #booking = :id, #until = :end"
    reasons = transact(
        [{"Put": put}]
        + [
            update("SEATS_TABLE", {"pk": show, "sk": s}, take, free, id=booking_id, end=now + HOLD_S, now=now)
            for s in seats
        ]
    )
    if not reasons:
        return reply(201, view(booking))
    if reasons[0] == "ConditionalCheckFailed":  # this request was here before
        old = find(booking_id)
        same = (old["show"], old["seats"]) == (show, seats)
        return reply(200, view(old)) if same else reply(422, {"error": "this key was used for other seats"})
    gone = [s for s, reason in zip(seats, reasons[1:], strict=True) if reason == "ConditionalCheckFailed"]
    return reply(409, {"error": "not free", "seats": gone})


def pay(customer: str, booking_id: str) -> dict[str, Any]:
    """The payment has arrived: the seats are sold, if they are still held."""
    booking = find(booking_id)
    if booking.get("customer") != customer:
        return reply(404, {"error": "no such booking"})
    held = "#state = :held AND #until >= :now"
    sell = update(
        "BOOKINGS_TABLE",
        {"pk": booking_id},
        "SET #state = :sold, #until = :never",
        held,
        held="HELD",
        sold="SOLD",
        never=SOLD,
        now=int(time.time()),
    )
    keep = [
        update(
            "SEATS_TABLE",
            {"pk": booking["show"], "sk": s},
            "SET #until = :never",
            "#booking = :id",
            never=SOLD,
            id=booking_id,
        )
        for s in booking["seats"]
    ]
    if transact([sell, *keep]) and find(booking_id)["state"] != "SOLD":
        return reply(410, {"error": "the seats were held for ten minutes"})
    return reply(200, view(find(booking_id)))


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    customer = event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"]
    try:
        if event["routeKey"] == "POST /bookings/{id}/payment":
            return pay(customer, event["pathParameters"]["id"])
        body, key = json.loads(event.get("body") or "{}"), event["headers"].get("idempotency-key")
        show, seats = body.get("show"), body.get("seats")
        named = isinstance(seats, list) and all(isinstance(s, str) and s for s in [show, *seats])
        if not key or not named or not 1 <= len(set(seats)) == len(seats) <= MAX_SEATS:
            return reply(
                400, {"error": f"show, 1 to {MAX_SEATS} different seats and an Idempotency-Key, please"}
            )
        return book(customer, show, seats, key)
    except Busy:
        return reply(503, {"error": "many customers want these seats, please try again"})
    except ClientError as e:
        print(json.dumps({"error": str(e)}))
        return reply(503, {"error": "please try again"})
