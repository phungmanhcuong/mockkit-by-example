"""Orders in DynamoDB. Every read is consistent: an order is read back moments after it is written."""

import os
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import ClientError

NEW, SHIPPED, REJECTED = "NEW", "SHIPPED", "REJECTED"


@dataclass(frozen=True)
class Order:
    id: str
    sku: str
    qty: int
    status: str = NEW
    label: str | None = None
    reason: str | None = None


def _table() -> Any:
    return boto3.resource("dynamodb").Table(os.environ["ORDERS_TABLE"])


def _is_condition(error: ClientError) -> bool:
    return bool(error.response["Error"]["Code"] == "ConditionalCheckFailedException")


def create(order: Order) -> bool:
    """Save a new order; False if this id is there already."""
    try:
        _table().put_item(
            Item={"pk": order.id, "sku": order.sku, "qty": order.qty, "status": order.status},
            ConditionExpression="attribute_not_exists(pk)",
        )
    except ClientError as e:
        if _is_condition(e):
            return False
        raise
    return True


def get(order_id: str) -> Order | None:
    item = _table().get_item(Key={"pk": order_id}, ConsistentRead=True).get("Item")
    if item is None:
        return None
    return Order(
        id=item["pk"],
        sku=item["sku"],
        qty=int(item["qty"]),
        status=item["status"],
        label=item.get("label"),
        reason=item.get("reason"),
    )


def finish(order_id: str, status: str, **details: str) -> bool:
    """Move a NEW order to its last status; False if another delivery of the message was faster."""
    names = {"#status": "status"} | {f"#{k}": k for k in details}
    values = {":status": status, ":new": NEW} | {f":{k}": v for k, v in details.items()}
    sets = ", ".join(f"{n} = :{n[1:]}" for n in names)
    try:
        _table().update_item(
            Key={"pk": order_id},
            UpdateExpression=f"SET {sets}",
            ConditionExpression="#status = :new",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
    except ClientError as e:
        if _is_condition(e):
            return False
        raise
    return True


def claim_mail(order_id: str) -> bool:
    """True for the first who wants to mail this order's invoice."""
    try:
        _table().update_item(
            Key={"pk": order_id},
            UpdateExpression="SET mailed = :yes",
            ConditionExpression="attribute_exists(pk) AND attribute_not_exists(mailed)",
            ExpressionAttributeValues={":yes": True},
        )
    except ClientError as e:
        if _is_condition(e):
            return False
        raise
    return True


def release_mail(order_id: str) -> None:
    _table().update_item(Key={"pk": order_id}, UpdateExpression="REMOVE mailed")
