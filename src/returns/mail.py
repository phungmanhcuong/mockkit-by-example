"""H: mails the news to the bookkeeping. SNS may deliver twice: a mail too many is better than one too few."""

import json
import os
from typing import Any

import boto3

SUBJECTS = {"closed": "Return refunded", "rejected": "Return rejected"}


def handler(event: dict[str, Any], context: object) -> None:
    for record in event["Records"]:
        news = json.loads(record["Sns"]["Message"])
        if news["kind"] == "closed":
            text = f"{news['qty']} x {news['sku']}, {news['refund_cents'] / 100:.2f} paid back"
        else:
            text = "; ".join(news["reasons"])
        boto3.client("sesv2").send_email(
            FromEmailAddress=os.environ["MAIL_FROM"],
            Destination={"ToAddresses": [os.environ["MAIL_TO"]]},
            Content={
                "Simple": {
                    "Subject": {"Data": f"{SUBJECTS[news['kind']]}: {news['id']}"},
                    "Body": {"Text": {"Data": text}},
                }
            },
        )
