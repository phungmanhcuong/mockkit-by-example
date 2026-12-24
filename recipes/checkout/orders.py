"""The state of each order. It only moves forward, and only one of two functions can make the same move:

OPEN -> PAID -> CANCELLED, or OPEN -> FAILED.
"""

import hashlib
import json
import os
import time
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key

Order = dict[str, Any]


def table() -> Any:
    return boto3.resource("dynamodb").Table(os.environ["ORDERS_TABLE"])


def plain(value: Any) -> Any:
    """DynamoDB gives every number as a Decimal, which JSON does not know."""
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return [plain(v) for v in value] if isinstance(value, list) else value


def id_for(customer: str, key: str) -> str:
    """The same request gets the same id."""
    return hashlib.sha256(json.dumps([customer, key]).encode()).hexdigest()[:20]


def find(order_id: str) -> Order | None:
    item = table().get_item(Key={"pk": order_id}, ConsistentRead=True).get("Item")
    return plain(item) if item else None


def must_find(order_id: str) -> Order:
    order = find(order_id)
    if order is None:
        raise KeyError(order_id)
    return order


def open_(order: Order) -> Order:
    """Write it down before anything is taken or charged. Of two equal requests, the first one's price
    counts."""
    orders = table()
    new = {**order, "state": "OPEN", "opened": int(time.time())}
    try:
        orders.put_item(Item=new, ConditionExpression=Attr("pk").not_exists())
        return new
    except orders.meta.client.exceptions.ConditionalCheckFailedException:
        return must_find(order["pk"])


def move(order: Order, old: str, new: str, **more: Any) -> Order:
    """From one state to the next. Returns the order as it is now: perhaps somebody else moved it."""
    orders, values = table(), {"state": new, **more}
    try:
        orders.update_item(
            Key={"pk": order["pk"]},
            UpdateExpression="SET " + ", ".join(f"#{name} = :{name}" for name in values),
            ConditionExpression=Attr("state").eq(old),
            ExpressionAttributeNames={f"#{name}": name for name in values},
            ExpressionAttributeValues={f":{name}": value for name, value in values.items()},
        )
        return {**order, **values}
    except orders.meta.client.exceptions.ConditionalCheckFailedException:
        return must_find(order["pk"])


def forgotten(older_than_s: int) -> list[Order]:
    """Open orders nobody works on any more."""
    old = Key("state").eq("OPEN") & Key("opened").lt(int(time.time()) - older_than_s)
    return [plain(item) for item in table().query(IndexName="by-state", KeyConditionExpression=old)["Items"]]
