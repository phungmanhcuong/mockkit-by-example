"""Every night: how many orders are in which state."""

import json
import os
from collections import Counter
from typing import Any

import boto3


def handler(event: dict[str, Any], context: object) -> dict[str, int]:
    pages = (
        boto3.client("dynamodb")
        .get_paginator("scan")
        .paginate(
            TableName=os.environ["ORDERS_TABLE"],
            ProjectionExpression="#status",
            ExpressionAttributeNames={"#status": "status"},
        )
    )
    counts = Counter(item["status"]["S"] for page in pages for item in page["Items"])
    boto3.client("s3").put_object(
        Bucket=os.environ["DOCUMENTS_BUCKET"],
        Key=f"reports/{event['time'][:10]}.json",
        Body=json.dumps(counts, sort_keys=True).encode(),
        ContentType="application/json",
    )
    return dict(counts)
