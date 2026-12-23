"""I: gives each closed return to the logistics partner, in a bucket of the partner's own AWS account."""

import json
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
from botocore.exceptions import ClientError

log = logging.getLogger()
_session: dict[str, Any] = {}  # credentials of the partner's role, kept while this Lambda lives


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    failed = []
    for record in event["Records"]:
        try:
            _hand_over(json.loads(record["body"]))
        except Exception:
            log.exception("message %s goes back to the queue", record["messageId"])
            failed.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failed}


def _hand_over(news: dict[str, Any]) -> None:
    body = json.dumps({"return": news["id"], "sku": news["sku"], "qty": news["qty"]}).encode()
    try:
        _put(news["id"], body)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ExpiredToken":
            raise
        _session.clear()  # ended early, for example because the partner revoked its sessions
        _put(news["id"], body)


def _put(claim_id: str, body: bytes) -> None:
    boto3.client("s3", **_credentials()).put_object(
        Bucket=os.environ["PARTNER_BUCKET"], Key=f"incoming/{claim_id}.json", Body=body
    )


def _credentials() -> dict[str, str]:
    if not _session or _session["Expiration"] - datetime.now(UTC) < timedelta(minutes=5):
        _session.update(
            boto3.client("sts").assume_role(
                RoleArn=os.environ["PARTNER_ROLE_ARN"],
                RoleSessionName="returns",
                ExternalId=os.environ["PARTNER_EXTERNAL_ID"],
            )["Credentials"]
        )
    return {
        "aws_access_key_id": _session["AccessKeyId"],
        "aws_secret_access_key": _session["SecretAccessKey"],
        "aws_session_token": _session["SessionToken"],
    }
