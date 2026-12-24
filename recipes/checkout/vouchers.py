"""Vouchers can be used once. The order that used one is written into it, so the same order may ask again."""

import os
import time
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr

from checkout.errors import Problem

Order = dict[str, Any]


class NotValid(Problem):
    status = 409


def table() -> Any:
    return boto3.resource("dynamodb").Table(os.environ["VOUCHERS_TABLE"])


def look(code: str, order_id: str) -> dict[str, int]:
    """What it is worth, for `pricing`. This takes nothing: only `redeem` does.

    A customer who clicks twice sends the same order twice. The second one finds the voucher used by the
    first, and that is no reason to refuse it. And a voucher that was given back a moment ago is free: hence
    `ConsistentRead`.
    """
    item = table().get_item(Key={"pk": code}, ConsistentRead=True).get("Item")
    if item is None or item.get("used_by", order_id) != order_id or item["until"] < time.time():
        raise NotValid("this voucher is not valid")  # not which of the three: codes could be guessed
    return {name: int(item[name]) for name in ("cents", "percent", "min") if name in item}


def redeem(order: Order) -> None:
    if not order["voucher"]:
        return
    vouchers = table()
    try:
        vouchers.update_item(
            Key={"pk": order["voucher"]},
            UpdateExpression="SET used_by = :id",
            ConditionExpression=Attr("pk").exists()
            & (Attr("used_by").not_exists() | Attr("used_by").eq(order["pk"])),
            ExpressionAttributeValues={":id": order["pk"]},
        )
    except vouchers.meta.client.exceptions.ConditionalCheckFailedException:
        raise NotValid("this voucher was used in the meantime") from None


def release(order: Order) -> None:
    if not order["voucher"]:
        return
    vouchers = table()
    try:
        vouchers.update_item(
            Key={"pk": order["voucher"]},
            UpdateExpression="REMOVE used_by",
            ConditionExpression=Attr("used_by").eq(order["pk"]),
        )
    except vouchers.meta.client.exceptions.ConditionalCheckFailedException:
        return  # another order has it, or nobody
