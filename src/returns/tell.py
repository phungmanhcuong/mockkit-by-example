"""H: the last step of the workflow: the news, and a record for the figures."""

import json
import os
from typing import Any

import boto3

from . import news


def handler(event: dict[str, Any], context: object) -> None:
    kind, claim = event["kind"], event["claim"]
    if kind == "closed":
        boto3.client("kinesis").put_record(
            StreamName=os.environ["FIGURES_STREAM"],
            PartitionKey=claim["sku"],  # one product, one shard: its records stay in order
            Data=json.dumps(
                {"reference": claim["reference"], "sku": claim["sku"], "qty": claim["qty"]}
            ).encode(),
        )
        news.publish(
            kind, claim["id"], sku=claim["sku"], qty=claim["qty"], refund_cents=claim["refund_cents"]
        )
    else:
        news.publish(kind, claim["id"], reference=claim["reference"])
