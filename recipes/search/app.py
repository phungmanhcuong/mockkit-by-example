"""Keeps a search index (Amazon OpenSearch) the same as a DynamoDB table, from the table's stream.

The stream may bring a record twice, and a retry may bring old ones after newer ones. Every product has a
version that only grows, and OpenSearch refuses what is not newer than what it has. One record that
OpenSearch can never take must not stop all that come after it: it goes to a queue for a person.
"""

import json
import os
from functools import cache
from typing import Any

import boto3
import urllib3
from boto3.dynamodb.types import TypeDeserializer
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

INDEX = "products"
LATER = (429, 500, 502, 503, 504)  # OpenSearch is busy: the same record may work later


@cache
def http() -> urllib3.PoolManager:
    return urllib3.PoolManager(timeout=urllib3.Timeout(connect=2, read=10), retries=False)


def plain(image: dict[str, Any]) -> dict[str, Any]:
    read = TypeDeserializer()
    return {name: read.deserialize(value) for name, value in image.items()}


def action(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The lines of a `_bulk` request for one change of the table."""
    change = record["dynamodb"]
    gone = record["eventName"] == "REMOVE"
    item = plain(change["OldImage"] if gone else change["NewImage"])
    version = int(item["version"]) + (1 if gone else 0)  # a delete is newer than the last thing it deletes
    where = {"_index": INDEX, "_id": item["pk"], "version": version, "version_type": "external"}
    if gone:
        return [{"delete": where}]
    return [
        {"index": where},
        {"name": item["name"], "cents": item["cents"], "tags": sorted(item.get("tags", []))},
    ]


def bulk(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Send them signed, and return what happened to each action."""
    url = os.environ["SEARCH_URL"] + "/_bulk"
    body = "".join(json.dumps(line, default=int) + "\n" for line in lines).encode()
    request = AWSRequest("POST", url, data=body, headers={"Content-Type": "application/x-ndjson"})
    session = boto3.Session()
    SigV4Auth(session.get_credentials(), "es", session.region_name).add_auth(request)
    answer = http().request("POST", url, body=body, headers=dict(request.headers))
    if answer.status != 200:
        raise RuntimeError(
            f"OpenSearch says {answer.status}"
        )  # nothing was done: Lambda brings all of them again
    return [next(iter(item.values())) for item in answer.json()["items"]]


def reject(record: dict[str, Any], result: dict[str, Any]) -> None:
    note = {"keys": record["dynamodb"]["Keys"], "status": result["status"], "error": result["error"]}
    queue = os.environ["REJECTED_QUEUE"]
    boto3.client("sqs").send_message(QueueUrl=queue, MessageBody=json.dumps(note))


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    records = event["Records"]
    results = bulk([line for record in records for line in action(record)])
    for record, result in zip(records, results, strict=True):
        if result["status"] in LATER:
            # from this record on everything comes again; what was done is then "not newer"
            return {"batchItemFailures": [{"itemIdentifier": record["dynamodb"]["SequenceNumber"]}]}
        # 409: the index has something newer. 404: a delete of what is not there
        if result["status"] >= 400 and result["status"] not in (404, 409):
            reject(record, result)
    return {"batchItemFailures": []}
