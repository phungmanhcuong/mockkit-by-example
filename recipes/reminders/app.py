"""Each night: a letter to everybody whose invoice is late. A friendly one, a second one, a last one.

The night can stop anywhere and start again. So each letter is noted before it is sent: a customer may miss
one after a crash, and gets the next one two weeks later. The other way round some would get two.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Any

import boto3
from botocore.exceptions import ClientError

LETTERS = {3: 1, 14: 2, 30: 3}  # from this day after the due date on: the number of the letter
TIME_FOR_ONE = 5_000  # milliseconds that must be left before the next letter is begun
SUBJECT = {
    "en": {1: "A friendly reminder", 2: "Second reminder", 3: "Last reminder"},
    "de": {1: "Freundliche Erinnerung", 2: "Zweite Mahnung", 3: "Letzte Mahnung"},
}


@cache
def aws(service: str) -> Any:
    return boto3.client(service)


def letter(days: int) -> int | None:
    """Which letter fits an invoice that is this many days late."""
    return max((number for start, number in LETTERS.items() if days >= start), default=None)


def late(today: date) -> Any:
    """All open invoices that are late enough for a letter, the oldest first. DynamoDB gives them in pages."""
    pages = aws("dynamodb").get_paginator("query")
    for page in pages.paginate(
        TableName=os.environ["INVOICES_TABLE"],
        IndexName="by-status",
        KeyConditionExpression="#status = :open AND due <= :day",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":open": {"S": "OPEN"},
            ":day": {"S": (today - timedelta(days=min(LETTERS))).isoformat()},
        },
    ):
        yield from page["Items"]


def note(invoice: str, number: int, before: int) -> bool:
    """Write down which letter the customer has. False: somebody was faster, or the invoice is paid by now.

    The index can be a moment behind, the table is not: so it is the table that decides.
    """
    client = aws("dynamodb")
    try:
        client.update_item(
            TableName=os.environ["INVOICES_TABLE"],
            Key={"pk": {"S": invoice}},
            UpdateExpression="SET letter = :number",
            ConditionExpression="#status = :open AND (letter = :before OR attribute_not_exists(letter))",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":number": {"N": str(number)},
                ":before": {"N": str(before)},
                ":open": {"S": "OPEN"},
            },
        )
    except client.exceptions.ConditionalCheckFailedException:
        return False
    return True


def send(customer: dict[str, Any], invoice: dict[str, Any], number: int) -> None:
    subject = SUBJECT[customer.get("language", {"S": "en"})["S"]][number]
    cents = int(invoice["cents"]["N"])
    text = f"{invoice['pk']['S']}: {cents // 100}.{cents % 100:02}"
    aws("sesv2").send_email(
        FromEmailAddress=os.environ["SENDER"],
        Destination={"ToAddresses": [customer["mail"]["S"]]},
        Content={"Simple": {"Subject": {"Data": subject}, "Body": {"Text": {"Data": text}}}},
    )


def remind(invoice: dict[str, Any], today: date) -> str:
    """One invoice. Returns what became of it."""
    number = letter((today - date.fromisoformat(invoice["due"]["S"])).days)
    before = int(invoice.get("letter", {"N": "0"})["N"])
    if number is None or number <= before:
        return "had it"
    key = {"pk": invoice["customer"]}
    customer = aws("dynamodb").get_item(TableName=os.environ["CUSTOMERS_TABLE"], Key=key).get("Item", {})
    if "mail" not in customer:
        return "by post"
    if not note(invoice["pk"]["S"], number, before):
        return "had it"
    try:
        send(customer, invoice, number)
    except ClientError as e:  # SES said no, so nothing was sent: tomorrow again
        note(invoice["pk"]["S"], before, number)
        print(json.dumps({"invoice": invoice["pk"]["S"], "error": e.response["Error"]["Code"]}))
        return "failed"
    return "sent"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    today = datetime.now(UTC).date()
    done = {"sent": 0, "had it": 0, "by post": 0, "failed": 0}
    for invoice in late(today):
        if context.get_remaining_time_in_millis() < TIME_FOR_ONE:
            return {**done, "finished": False}
        done[remind(invoice, today)] += 1
    return {**done, "finished": True}
