"""One topic for all news about returns. Who hears what is decided by the filters in Terraform."""

import json
import os
from typing import Any

import boto3


def publish(kind: str, claim_id: str, **more: Any) -> None:
    """kind: closed, rejected, review, stuck or late."""
    boto3.client("sns").publish(
        TopicArn=os.environ["NEWS_TOPIC_ARN"],
        Message=json.dumps({"kind": kind, "id": claim_id, **more}),
        MessageAttributes={"kind": {"DataType": "String", "StringValue": kind}},
    )
