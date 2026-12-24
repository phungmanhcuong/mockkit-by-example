"""Writes the sales figures of a month: starts a query on Amazon Athena, waits for it, and stores the result.

A query takes seconds or many minutes, and costs money for what it reads. So the function does not start the
same query twice when it is repeated, does not ask every millisecond, and stops the query when its own time
is up.
"""

import csv
import hashlib
import io
import json
import os
import re
import time
from typing import Any

import boto3

QUERY = """
SELECT country, count(*) AS orders, sum(cents) AS cents
FROM orders WHERE month = ? GROUP BY country ORDER BY country
"""
SPARE_MS = 10_000
TRIES = 2


class Failed(Exception):
    pass


def start(month: str, attempt: int) -> str:
    """Athena answers a token it knows with the query it has. A failed one stays failed: hence `attempt`."""
    token = hashlib.sha256(f"{os.environ['WORKGROUP']} {QUERY} {month} {attempt}".encode()).hexdigest()
    answer = boto3.client("athena").start_query_execution(
        QueryString=QUERY,
        ExecutionParameters=[f"'{month}'"],  # never put into the text of the query
        QueryExecutionContext={"Database": os.environ["DATABASE"]},
        WorkGroup=os.environ["WORKGROUP"],
        ClientRequestToken=token,
    )
    return str(answer["QueryExecutionId"])


def wait(query: str, context: Any) -> dict[str, Any]:
    """The query when it has ended, well or not."""
    athena, pause = boto3.client("athena"), 0.5
    while True:
        found = athena.get_query_execution(QueryExecutionId=query)["QueryExecution"]
        if found["Status"]["State"] not in ("QUEUED", "RUNNING"):
            return dict(found)
        if context.get_remaining_time_in_millis() < SPARE_MS + pause * 1000:
            athena.stop_query_execution(QueryExecutionId=query)  # nobody would read the result
            raise TimeoutError(f"query {query} takes too long")
        time.sleep(pause)
        pause = min(pause * 1.5, 10)


def rows(query: str) -> list[list[str]]:
    """All pages. A cell without a value has no `VarCharValue`; the first row of all is the header."""
    pages = boto3.client("athena").get_paginator("get_query_results").paginate(QueryExecutionId=query)
    return [
        [cell.get("VarCharValue", "") for cell in row["Data"]]
        for p in pages
        for row in p["ResultSet"]["Rows"]
    ]


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    month = str(event.get("month", ""))
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise ValueError(f"not a month: {month!r}")
    for attempt in range(1, TRIES + 1):
        done = wait(query := start(month, attempt), context)
        if done["Status"]["State"] == "SUCCEEDED":
            break
        error = done["Status"].get("AthenaError", {})
        if attempt == TRIES or not error.get("Retryable"):
            raise Failed(done["Status"].get("StateChangeReason", done["Status"]["State"]))
    header, *body = rows(query)
    text = io.StringIO()
    csv.writer(text, lineterminator="\n").writerows([header, *body])
    bucket, key = os.environ["REPORTS_BUCKET"], f"sales/{month}.csv"
    boto3.client("s3").put_object(
        Bucket=bucket, Key=key, Body=text.getvalue().encode(), ContentType="text/csv"
    )
    read = done["Statistics"]["DataScannedInBytes"]
    news = {"report": f"s3://{bucket}/{key}", "countries": len(body), "megabytes": round(read / 1e6, 1)}
    boto3.client("sns").publish(TopicArn=os.environ["NEWS_TOPIC"], Message=json.dumps(news))
    return news
