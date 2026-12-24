"""Empties a bucket before CloudFormation deletes it: the function behind a custom resource.

CloudFormation waits for an answer at a web address that comes with the event. Without one the whole stack
hangs for an hour. So this function answers whatever happens. And because it deletes files, it only does so
for a bucket that it was given at a create that went well.
"""

import json
import os
import time
from collections.abc import Iterator
from typing import Any

import boto3
import urllib3
from botocore.exceptions import ClientError

SPARE_MS = 15_000
MAX_RUNS = 20  # a function that calls itself must stop some day
PREFIX = "emptied-with-the-stack:"  # the id of a resource whose create went well

http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=3, read=5), retries=False)


class Unfinished(Exception):
    pass


def answer(event: dict[str, Any], status: str, resource: str, reason: str = "") -> None:
    body = {k: event[k] for k in ("StackId", "RequestId", "LogicalResourceId")}
    # the whole answer may have 4096 bytes: a longer one is ignored, and the stack hangs
    body |= {"Status": status, "PhysicalResourceId": resource, "Reason": reason[:500] or "done"}
    for attempt in range(4):
        if attempt:
            time.sleep(attempt)
        try:
            # S3 has signed this address for a request without a content type
            sent = http.request(
                "PUT", event["ResponseURL"], body=json.dumps(body).encode(), headers={"content-type": ""}
            )
        except urllib3.exceptions.HTTPError:
            continue
        if sent.status == 200:
            return
    raise RuntimeError("CloudFormation did not take the answer")  # Lambda tries the event again


def versions(bucket: str) -> Iterator[list[dict[str, str]]]:
    """All versions and delete markers, up to 1000 at a time: as many as one delete may name."""
    pages = boto3.client("s3").get_paginator("list_object_versions").paginate(Bucket=bucket)
    for page in pages:
        found = page.get("Versions", []) + page.get("DeleteMarkers", [])
        if found:
            yield [{"Key": f["Key"], "VersionId": f["VersionId"]} for f in found]


def empty(bucket: str, context: Any) -> None:
    try:
        for some in versions(bucket):
            done = boto3.client("s3").delete_objects(Bucket=bucket, Delete={"Objects": some, "Quiet": True})
            if errors := done.get("Errors"):  # the answer is a 200 all the same
                first = errors[0]
                raise RuntimeError(f"{len(errors)} files stay, the first is {first['Key']}: {first['Code']}")
            if context.get_remaining_time_in_millis() < SPARE_MS:
                raise Unfinished
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchBucket":  # somebody was faster: that is fine
            raise


def go_on(event: dict[str, Any], context: Any) -> None:
    """Call itself for the rest. What is deleted is gone, so the next run simply starts from the front."""
    runs = event.get("Runs", 1)
    if runs >= MAX_RUNS:
        raise RuntimeError(f"not empty after {runs} runs")
    payload = json.dumps({**event, "Runs": runs + 1}).encode()
    boto3.client("lambda").invoke(FunctionName=context.function_name, InvocationType="Event", Payload=payload)


def handler(event: dict[str, Any], context: Any) -> None:
    kind, bucket = event["RequestType"], event["ResourceProperties"].get("Bucket", "")
    resource = event.get("PhysicalResourceId", "create-failed")
    try:
        if kind == "Delete":
            if resource == PREFIX + bucket:
                empty(bucket, context)
        else:
            boto3.client("s3").head_bucket(Bucket=bucket, ExpectedBucketOwner=os.environ["ACCOUNT"])
            # another bucket is another resource: CloudFormation then sends a delete for the old one
            resource = PREFIX + bucket
    except Unfinished:
        try:
            return go_on(event, context)  # no answer yet: the last run gives it
        except Exception as e:
            return answer(event, "FAILED", resource, f"{type(e).__name__}: {e}")
    except Exception as e:
        return answer(event, "FAILED", resource, f"{type(e).__name__}: {e}")
    answer(event, "SUCCESS", resource)
