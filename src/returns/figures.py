"""J: counts returned pieces per product from the stream. A record may come twice, but counts once."""

import base64
import json
import logging
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError

log = logging.getLogger()


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    for record in event["Records"]:
        number = record["kinesis"]["sequenceNumber"]
        try:
            returned = json.loads(base64.b64decode(record["kinesis"]["data"]))
            reference, sku, qty = returned["reference"], returned["sku"], int(returned["qty"])
        except (ValueError, KeyError, TypeError):
            # It would fail each time, and Lambda would give up on it and on the good ones behind it.
            log.exception("record %s is left out", number)
            continue
        try:
            _count(reference, sku, qty)
        except ClientError:
            log.exception("record %s and those behind it come again", number)
            return {"batchItemFailures": [{"itemIdentifier": number}]}
    return {"batchItemFailures": []}


def _count(reference: str, sku: str, qty: int) -> None:
    db, table = boto3.client("dynamodb"), os.environ["FIGURES_TABLE"]
    try:
        db.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": table,
                        "Item": {"pk": {"S": f"seen#{reference}"}},
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
                {
                    "Update": {
                        "TableName": table,
                        "Key": {"pk": {"S": f"sku#{sku}"}},
                        "UpdateExpression": "ADD pieces :qty, claims :one",
                        "ExpressionAttributeValues": {":qty": {"N": str(qty)}, ":one": {"N": "1"}},
                    }
                },
            ]
        )
    except db.exceptions.TransactionCanceledException as e:
        if e.response["CancellationReasons"][0].get("Code") != "ConditionalCheckFailed":
            raise
