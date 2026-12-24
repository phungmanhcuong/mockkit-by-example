"""Tells the rest of the company. An order is an order, also when nobody hears about it: this never fails."""

import json
import os
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError


def tell(kind: str, order: dict[str, Any]) -> bool:
    detail = {
        "order": order["pk"],
        "customer": order["customer"],
        "total": order["price"]["total"],
    }  # not the card
    entry = {
        "EventBusName": os.environ["BUS"],
        "Source": "shop",
        "DetailType": kind,
        "Detail": json.dumps(detail),
    }
    try:
        answer = boto3.client("events").put_events(Entries=[entry])
        trouble = answer["Entries"][0].get("ErrorCode") if answer["FailedEntryCount"] else None  # still a 200
    except (ClientError, BotoCoreError) as e:
        trouble = str(e)
    if trouble:
        print(json.dumps({"not told": kind, "order": order["pk"], "error": trouble}))
    return not trouble
