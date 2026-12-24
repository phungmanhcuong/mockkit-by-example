"""Who buys, from the table `customers`. Somebody we do not know yet is an ordinary customer."""

import os

import boto3


def group(customer: str) -> str:
    item = (
        boto3.resource("dynamodb")
        .Table(os.environ["CUSTOMERS_TABLE"])
        .get_item(Key={"pk": customer})
        .get("Item")
    )
    return str(item.get("group", "normal")) if item else "normal"
