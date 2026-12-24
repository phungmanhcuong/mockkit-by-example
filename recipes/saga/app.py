"""Carries out an order at three places that share no transaction: stock, payment, parcel service.

Each step is written down when it is done. If the function dies, the message comes again and the work goes
on where it stopped. If a place says no, the steps before are undone, the last one first. The function can
die between a step and its note, so every step may run twice: each place gets the order's id and does the
work once.
"""

import json
import os
from collections.abc import Callable
from functools import cache
from typing import Any

import boto3
import urllib3
from boto3.dynamodb.conditions import Attr

Order = dict[str, Any]
http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=2, read=5), retries=False)


class Refused(Exception):
    """A final no. Every other error means: try again later."""


@cache
def table(variable: str) -> Any:
    return boto3.resource("dynamodb").Table(os.environ[variable])


def reserve(order: Order) -> None:
    """The note about the order and the new number are one write."""
    stock = table("STOCK_TABLE")
    try:
        stock.update_item(
            Key={"pk": order["sku"]},
            UpdateExpression="SET qty = qty - :n, held.#o = :n",
            ConditionExpression="qty >= :n AND attribute_not_exists(held.#o)",
            ExpressionAttributeNames={"#o": order["id"]},
            ExpressionAttributeValues={":n": order["qty"]},
        )
    except stock.meta.client.exceptions.ConditionalCheckFailedException:
        item = stock.get_item(Key={"pk": order["sku"]}, ConsistentRead=True).get("Item", {})
        if order["id"] not in item.get("held", {}):
            raise Refused("sold out") from None


def put_back(order: Order) -> None:
    stock = table("STOCK_TABLE")
    try:
        stock.update_item(
            Key={"pk": order["sku"]},
            UpdateExpression="SET qty = qty + :n REMOVE held.#o",
            ConditionExpression="attribute_exists(held.#o)",
            ExpressionAttributeNames={"#o": order["id"]},
            ExpressionAttributeValues={":n": order["qty"]},
        )
    except stock.meta.client.exceptions.ConditionalCheckFailedException:
        return  # done before


def post(url: str, order: Order, **body: Any) -> None:
    """The partner does the work once for each key, however often we ask."""
    key = f"{order['id']}:{url.rsplit('/', 1)[1]}"
    headers = {"content-type": "application/json", "idempotency-key": key}
    answer = http.request("POST", url, body=json.dumps(body).encode(), headers=headers)
    if answer.status in (402, 422):
        raise Refused(answer.json()["reason"])
    if answer.status not in (200, 201):
        raise RuntimeError(f"{url} says {answer.status}")


def charge(order: Order) -> None:
    post(os.environ["PAYMENT_URL"] + "/charges", order, cents=order["cents"], card=order["card"])


def pay_back(order: Order) -> None:
    post(os.environ["PAYMENT_URL"] + "/refunds", order, charge=f"{order['id']}:charges", cents=order["cents"])


def ship(order: Order) -> None:
    post(os.environ["PARCEL_URL"] + "/parcels", order, address=order["address"])


STEPS: list[tuple[Callable[[Order], None], Callable[[Order], None] | None]] = [
    (reserve, put_back),
    (charge, pay_back),
    (ship, None),  # the last one: nothing after it can fail
]


def save(saga: dict[str, Any], **changes: Any) -> None:
    """Write the next state, if nobody else did. A message can be worked on twice at the same time."""
    old = saga["version"]
    saga.update(changes, version=old + 1)
    table("SAGAS_TABLE").put_item(
        Item=saga, ConditionExpression=Attr("pk").not_exists() if old == 0 else Attr("version").eq(old)
    )


def work(order: Order) -> None:
    found = table("SAGAS_TABLE").get_item(Key={"pk": order["id"]}, ConsistentRead=True).get("Item")
    saga = dict(found or {"pk": order["id"], "state": "RUNNING", "done": 0, "version": 0})
    saga["done"] = int(saga["done"])
    while saga["state"] == "RUNNING":
        try:
            STEPS[saga["done"]][0](order)
        except Refused as e:
            save(saga, state="UNDOING" if saga["done"] else "CANCELLED", reason=str(e))
        else:
            done = saga["done"] + 1
            save(saga, done=done, state="DONE" if done == len(STEPS) else "RUNNING")
    while saga["state"] == "UNDOING":
        undo = STEPS[saga["done"] - 1][1]
        assert undo is not None  # noqa: S101 - only the last step has none
        undo(order)
        save(saga, done=saga["done"] - 1, state="UNDOING" if saga["done"] > 1 else "CANCELLED")


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    failed = []
    for record in event["Records"]:
        try:
            work(json.loads(record["body"]))
        except Exception as e:  # one order must not hold up the others
            print(json.dumps({"message": record["messageId"], "error": f"{type(e).__name__}: {e}"}))
            failed.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failed}
