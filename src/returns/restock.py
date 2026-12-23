"""F: the goods are back. Stock and claim change together or not at all."""

import hashlib
import os
from typing import Any

import boto3

from . import store


class Busy(Exception):
    """Somebody else writes the same item; the workflow tries again."""


class CannotRestock(Exception):
    """The stock has no such product, or the claim is not waiting for this."""


def handler(event: dict[str, Any], context: object) -> None:
    db = boto3.client("dynamodb")
    try:
        db.transact_write_items(
            ClientRequestToken=hashlib.sha256(event["reference"].encode()).hexdigest()[:36],
            TransactItems=[
                {
                    "Update": {
                        "TableName": os.environ["STOCK_TABLE"],
                        "Key": {"pk": {"S": event["sku"]}},
                        "UpdateExpression": "ADD pieces :qty",
                        "ConditionExpression": "attribute_exists(pk)",
                        "ExpressionAttributeValues": {":qty": {"N": str(event["qty"])}},
                    }
                },
                {
                    "Update": {
                        "TableName": os.environ["CLAIMS_TABLE"],
                        "Key": {"id": {"S": event["id"]}},
                        "UpdateExpression": "SET #status = :closed",
                        "ConditionExpression": "#status = :refunding AND attempt = :attempt",
                        "ExpressionAttributeNames": {"#status": "status"},
                        "ExpressionAttributeValues": {
                            ":closed": {"S": store.CLOSED},
                            ":refunding": {"S": store.REFUNDING},
                            ":attempt": {"N": str(event["attempt"])},
                        },
                    }
                },
            ],
        )
    except db.exceptions.TransactionCanceledException as e:
        stock, claim = (r.get("Code", "None") for r in e.response["CancellationReasons"])
        if "TransactionConflict" in (stock, claim):
            raise Busy(event["reference"]) from e
        if claim == "ConditionalCheckFailed":
            saved = store.get(event["id"])
            if saved and saved["status"] == store.CLOSED and saved["attempt"] == event["attempt"]:
                return  # an earlier try did it, and its answer was lost
        raise CannotRestock(f"stock: {stock}, claim: {claim}") from e
