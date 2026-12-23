"""Mails each new invoice to the bookkeeping."""

import json
import os
from typing import Any
from urllib.parse import unquote_plus

import boto3

from . import store


def handler(event: dict[str, Any], context: object) -> None:
    for record in event.get("Records", []):  # S3 sends a test event without Records when it is connected
        bucket, key = record["s3"]["bucket"]["name"], unquote_plus(record["s3"]["object"]["key"])
        invoice = json.loads(boto3.client("s3").get_object(Bucket=bucket, Key=key)["Body"].read())
        if not store.claim_mail(invoice["order_id"]):
            continue
        try:
            _send(invoice)
        except Exception:
            store.release_mail(invoice["order_id"])  # Lambda tries again
            raise


def _send(invoice: dict[str, Any]) -> None:
    text = "{order_id}: {qty} x {sku}, label {label}, total {total:.2f}".format(
        **invoice, total=invoice["total_cents"] / 100
    )
    boto3.client("sesv2").send_email(
        FromEmailAddress=os.environ["MAIL_FROM"],
        Destination={"ToAddresses": [os.environ["MAIL_TO"]]},
        Content={
            "Simple": {
                "Subject": {"Data": f"Invoice {invoice['order_id']}"},
                "Body": {"Text": {"Data": text}},
            }
        },
    )
