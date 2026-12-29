"""POST /reserve: takes goods from the shelf, and tells the packing team. All tests here are about it."""

import json
import os
from typing import Any

import boto3
from botocore.exceptions import ClientError


def change(sku: str, by: int) -> None:
    """Takes goods (a number below zero) or puts them back. The write itself checks that enough are there."""
    boto3.resource("dynamodb").Table(os.environ["STOCK_TABLE"]).update_item(
        Key={"sku": sku},
        UpdateExpression="ADD qty :by",
        ConditionExpression="qty >= :least",
        ExpressionAttributeValues={":by": by, ":least": max(-by, 0)},
    )


def tell(order: dict[str, Any]) -> None:
    boto3.client("sqs").send_message(QueueUrl=os.environ["PACKING_QUEUE"], MessageBody=json.dumps(order))


def answer(code: int, **body: str) -> dict[str, Any]:
    return {"statusCode": code, "body": json.dumps(body)}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    order = json.loads(event["body"])
    try:
        change(order["sku"], -order["qty"])
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return answer(409, error="not enough in stock")
        return answer(503, error="please try again")
    try:
        tell(order)
    except ClientError:
        change(order["sku"], order["qty"])  # nobody will pack it: back on the shelf
        return answer(503, error="please try again")
    return answer(202, status="reserved")
