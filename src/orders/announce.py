"""Tells the event bus which orders are finished. It reads the table's stream, so no change is missed."""

import json
import os
from typing import Any

import boto3

from . import store

KINDS = {store.SHIPPED: "OrderShipped", store.REJECTED: "OrderRejected"}


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    news = [(r["dynamodb"]["SequenceNumber"], entry) for r in event["Records"] if (entry := _entry(r))]
    if not news:
        return {"batchItemFailures": []}
    # Terraform sends at most 10 records, which is also the most PutEvents takes
    answer = boto3.client("events").put_events(Entries=[entry for _, entry in news])
    for (number, _), result in zip(news, answer["Entries"], strict=True):
        if "ErrorCode" in result:  # Lambda starts again here, so the later ones may be announced twice
            return {"batchItemFailures": [{"itemIdentifier": number}]}
    return {"batchItemFailures": []}


def _entry(record: dict[str, Any]) -> dict[str, Any] | None:
    old, new = (record["dynamodb"].get(k, {}) for k in ("OldImage", "NewImage"))
    if old.get("status") != {"S": store.NEW} or new.get("status", {}).get("S") not in KINDS:
        return None  # a new order, or a change of one that is finished already
    detail = {"id": new["pk"]["S"], "sku": new["sku"]["S"], "qty": int(new["qty"]["N"])}
    detail |= {k: new[k]["S"] for k in ("label", "reason") if k in new}
    return {
        "EventBusName": os.environ["BUS_NAME"],
        "Source": "orders",
        "DetailType": KINDS[new["status"]["S"]],
        "Detail": json.dumps(detail),
    }
