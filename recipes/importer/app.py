"""Reads a price list of any size from S3 into DynamoDB, also when one run is too short for the whole file.

The file is read as a stream. Shortly before its time is up the function calls itself with the byte it has
come to. Rows that cannot be used go into a file of their own, with the reason, and do not stop the others.
"""

import csv
import json
import os
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

BATCH = 25  # BatchWriteItem takes no more
SPARE_MS = 20_000
FIELDS = ["sku", "name", "cents"]


class Changed(Exception):
    """The file was replaced while it was read. The new one has an event of its own."""


def jobs(event: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """New files from S3, or the rest of a file from the function itself."""
    if "job" in event:
        yield event["job"]
    for record in event.get("Records", []):
        s3 = record["s3"]
        key = unquote_plus(s3["object"]["key"])  # S3 sends `price list.csv` as `price+list.csv`
        start = {"at": 0, "part": 0, "rows": 0}
        yield {"bucket": s3["bucket"]["name"], "key": key, "etag": s3["object"]["eTag"], **start}


def lines(job: dict[str, Any]) -> Iterator[tuple[int, str]]:
    """Each line from byte `at` on, with the place where the next one starts."""
    try:
        answer = boto3.client("s3").get_object(
            Bucket=job["bucket"], Key=job["key"], IfMatch=job["etag"], Range=f"bytes={job['at']}-"
        )
    except ClientError as e:
        if e.response["Error"]["Code"] in ("PreconditionFailed", "NoSuchKey"):
            raise Changed from e
        if e.response["Error"]["Code"] == "InvalidRange":  # an empty file has no first byte
            return
        raise
    at = job["at"]
    for raw in answer["Body"].iter_lines(keepends=True):
        at += len(raw)
        yield at, raw.decode("utf-8-sig", errors="replace").rstrip("\r\n")


def read(line: str) -> dict[str, Any]:
    """One product, or a ValueError that says what is wrong with the row."""
    cells = next(csv.reader([line], delimiter=";"), [])
    if len(cells) != len(FIELDS):
        raise ValueError(f"{len(cells)} cells instead of {len(FIELDS)}")
    sku, name, cents = (c.strip() for c in cells)
    if not sku or "�" in line:
        raise ValueError("no sku" if not sku else "not UTF-8")
    if not cents.isdecimal() or int(cents) == 0:
        raise ValueError(f"not a price: {cents}")
    return {"pk": sku, "name": name, "cents": int(cents)}


def write(items: dict[str, dict[str, Any]]) -> None:
    """Up to 25 items. DynamoDB may take only some of them, and then says which are left."""
    table = os.environ["PRICES_TABLE"]
    left = {table: [{"PutRequest": {"Item": item}} for item in items.values()]} if items else {}
    for attempt in range(6):
        if attempt:
            time.sleep(0.05 * 2**attempt)
        if left:
            left = boto3.resource("dynamodb").batch_write_item(RequestItems=left)["UnprocessedItems"]
        if not left:
            return
    raise RuntimeError(f"DynamoDB is too busy: {len(left[table])} items left")


def work(job: dict[str, Any], context: Any) -> dict[str, Any]:
    items: dict[
        str, dict[str, Any]
    ] = {}  # by sku: a batch must not hold a key twice, and the last row counts
    bad: list[str] = []
    rest = None
    for after, line in lines(job):
        if line and line != ";".join(FIELDS):
            try:
                item = read(line)
                items[item["pk"]] = item
            except ValueError as e:
                bad.append(f"{line};{e}")
        if len(items) == BATCH:
            write(items)
            job["rows"] += len(items)
            items = {}
            if context.get_remaining_time_in_millis() < SPARE_MS:
                rest = after
                break
    write(items)
    job["rows"] += len(items)
    if bad:  # one file for each run: S3 cannot add to a file
        name = f"rejected/{job['key']}.{job['part']}.csv"
        boto3.client("s3").put_object(Bucket=job["bucket"], Key=name, Body="\n".join(bad).encode())
    if rest is not None:
        event = {"job": {**job, "at": rest, "part": job["part"] + 1}}
        boto3.client("lambda").invoke(
            FunctionName=context.function_name, InvocationType="Event", Payload=json.dumps(event).encode()
        )
    return {"key": job["key"], "rows": job["rows"], "bad": len(bad), "done": rest is None}


def handler(event: dict[str, Any], context: Any) -> list[dict[str, Any]]:
    done = []
    for job in jobs(event):
        try:
            done.append(work(job, context))
        except Changed:
            done.append({"key": job["key"], "rows": job["rows"], "bad": 0, "done": False})
    print(json.dumps(done))
    return done
