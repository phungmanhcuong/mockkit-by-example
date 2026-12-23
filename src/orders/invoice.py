"""Writes the invoice of a shipped order to S3, once, however often its event arrives."""

import json
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError


def handler(event: dict[str, Any], context: object) -> None:
    order = event["detail"]
    price = boto3.resource("dynamodb").Table(os.environ["PRICES_TABLE"]).get_item(Key={"pk": order["sku"]})
    if "Item" not in price:
        raise LookupError(f"no price for {order['sku']}")
    cents = int(price["Item"]["cents"])
    invoice = {
        "order_id": order["id"],
        "label": order["label"],
        "sku": order["sku"],
        "qty": order["qty"],
        "total_cents": cents * order["qty"],
    }
    try:
        boto3.client("s3").put_object(
            Bucket=os.environ["DOCUMENTS_BUCKET"],
            Key=f"invoices/{order['id']}.json",
            Body=json.dumps(invoice).encode(),
            ContentType="application/json",
            IfNoneMatch="*",  # a price that changed meanwhile must not change an invoice
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "PreconditionFailed":
            raise
