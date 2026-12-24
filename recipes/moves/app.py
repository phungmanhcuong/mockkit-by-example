"""Books stock movements from a FIFO queue: in order for each article, several articles at the same time.

The queue keeps the order inside a group, here the article. That holds only if the function plays along:
when one movement fails, all later ones of the article must go back to the queue as well, and the other
articles must not.
"""

import json
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

AT_ONCE = 5
GIVE_UP_AFTER = 3  # tries of a movement that is wrong in itself


class Refused(Exception):
    """Wrong in itself: another try will most likely not help. Every other error is somebody's outage."""


@cache
def db() -> Any:
    return boto3.client("dynamodb", config=Config(max_pool_connections=AT_ONCE))


def book(sku: str, number: int, change: int) -> None:
    """One movement. The queue forgets after five minutes what it has seen, the table does not."""
    client = db()
    try:
        client.update_item(
            TableName=os.environ["STOCK_TABLE"],
            Key={"pk": {"S": sku}},
            UpdateExpression="SET #last = :number ADD qty :change",
            ConditionExpression="(attribute_not_exists(#last) OR #last < :number)"
            + (" AND qty >= :needed" if change < 0 else ""),
            ExpressionAttributeNames={"#last": "last"},
            ExpressionAttributeValues={
                ":number": {"N": str(number)},
                ":change": {"N": str(change)},
                **({":needed": {"N": str(-change)}} if change < 0 else {}),
            },
            ReturnValuesOnConditionCheckFailure="ALL_OLD",
        )
    except client.exceptions.ConditionalCheckFailedException as e:
        item = e.response.get("Item", {})
        if int(item.get("last", {"N": "-1"})["N"]) >= number:
            return  # booked before
        raise Refused(f"{sku}: only {item.get('qty', {'N': '0'})['N']} left, {-change} wanted") from None


def read(body: str) -> tuple[int, int]:
    try:
        move = json.loads(body)
        return int(move["number"]), int(move["change"])
    except (ValueError, KeyError, TypeError) as e:
        raise Refused(f"not a movement: {type(e).__name__}") from None


def set_aside(record: dict[str, Any], why: str) -> None:
    """For a person. If this fails, the message comes again: it is never in no queue."""
    boto3.client("sqs").send_message(
        QueueUrl=os.environ["REFUSED_QUEUE"],
        MessageBody=json.dumps({"movement": record["body"], "why": why}),
        MessageGroupId=record["attributes"]["MessageGroupId"],
        MessageDeduplicationId=record["messageId"],
    )


def work(records: list[dict[str, Any]]) -> list[str]:
    """The movements of one article, up to the first that fails. Returns what has to come again.

    The ones behind it come again with it, and SQS counts that as a try for them, too. With only
    `maxReceiveCount` they would all end in the dead-letter queue. So the function takes the wrong one out.
    """
    for n, record in enumerate(records):
        try:
            book(record["attributes"]["MessageGroupId"], *read(record["body"]))
        except Exception as e:
            print(json.dumps({"message": record["messageId"], "error": f"{type(e).__name__}: {e}"}))
            if (
                isinstance(e, Refused)
                and int(record["attributes"]["ApproximateReceiveCount"]) >= GIVE_UP_AFTER
            ):
                try:
                    set_aside(record, str(e))
                    continue
                except ClientError as trouble:
                    print(json.dumps({"message": record["messageId"], "error": str(trouble)}))
            return [r["messageId"] for r in records[n:]]
    return []


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    groups = defaultdict(list)
    for record in event["Records"]:
        groups[record["attributes"]["MessageGroupId"]].append(record)
    db()  # made before the threads start: each would make a client of its own, with exceptions of its own
    with ThreadPoolExecutor(AT_ONCE) as pool:
        failed = [message for messages in pool.map(work, groups.values()) for message in messages]
    return {"batchItemFailures": [{"itemIdentifier": message} for message in failed]}
