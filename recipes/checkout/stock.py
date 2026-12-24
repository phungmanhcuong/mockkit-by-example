"""How much is there. All lines of an order are taken in one transaction, with a note that they were."""

import os
from typing import Any

import boto3

from checkout.errors import Problem, Unavailable

Order = dict[str, Any]


class SoldOut(Problem):
    status = 409


def transact(note: dict[str, Any], changes: list[dict[str, Any]]) -> list[str]:
    """[] when all was written, else the reason of each item: first the note, then the lines."""
    client = boto3.resource("dynamodb").meta.client
    try:
        client.transact_write_items(TransactItems=[note, *changes])
        return []
    except client.exceptions.TransactionCanceledException as e:
        reasons = [r["Code"] for r in e.response["CancellationReasons"]]
    if "ConditionalCheckFailed" not in reasons:
        raise Unavailable("many customers want the same thing")
    return reasons


def change(line: dict[str, Any], expression: str, condition: str) -> dict[str, Any]:
    return {
        "Update": {
            "TableName": os.environ["STOCK_TABLE"],
            "Key": {"pk": line["sku"]},
            "UpdateExpression": expression,
            "ConditionExpression": condition,
            "ExpressionAttributeValues": {":n": line["qty"]},
        }
    }


def reserve(order: Order) -> None:
    note = {
        "TableName": os.environ["RESERVATIONS_TABLE"],
        "Item": {"pk": order["pk"]},
        "ConditionExpression": "attribute_not_exists(pk)",
    }
    take = [change(line, "SET qty = qty - :n", "qty >= :n") for line in order["lines"]]
    reasons = transact({"Put": note}, take)
    if reasons and reasons[0] != "ConditionalCheckFailed":  # else: taken by an earlier try of this order
        gone = [line["sku"] for line, r in zip(order["lines"], reasons[1:], strict=True) if r != "None"]
        raise SoldOut("not enough in stock", skus=gone)


def release(order: Order) -> None:
    """Without the note nothing was taken, or it was put back before: then nothing happens."""
    note = {
        "TableName": os.environ["RESERVATIONS_TABLE"],
        "Key": {"pk": order["pk"]},
        "ConditionExpression": "attribute_exists(pk)",
    }
    transact(
        {"Delete": note},
        [change(line, "SET qty = qty + :n", "attribute_exists(pk)") for line in order["lines"]],
    )
