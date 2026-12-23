"""Keeps the newest version of every quote. The event may come twice, late, or after a newer one."""

import os
from typing import Any

import boto3
from botocore.exceptions import ClientError


def handler(event: dict[str, Any], context: object) -> None:
    table = boto3.resource("dynamodb").Table(os.environ["QUOTES_TABLE"])
    try:
        table.put_item(
            Item=event,
            ConditionExpression="attribute_not_exists(id) OR version < :new",
            ExpressionAttributeValues={":new": event["version"]},
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
