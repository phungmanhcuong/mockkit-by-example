"""B: a receipt was uploaded; Textract starts to read it and tells a topic when it is done."""

import hashlib
import os
from typing import Any
from urllib.parse import unquote_plus

import boto3


def handler(event: dict[str, Any], context: object) -> None:
    for record in event["Records"]:
        bucket, thing = record["s3"]["bucket"]["name"], record["s3"]["object"]
        key = unquote_plus(thing["key"])
        boto3.client("textract").start_document_text_detection(
            DocumentLocation={"S3Object": {"Bucket": bucket, "Name": key}},
            # the same upload twice is one job; another file under the same key is another job
            ClientRequestToken=hashlib.sha256(f"{key} {thing['eTag']}".encode()).hexdigest(),
            JobTag=key.removeprefix("receipts/").removesuffix(".pdf"),
            NotificationChannel={
                "SNSTopicArn": os.environ["TEXTS_TOPIC_ARN"],
                "RoleArn": os.environ["TEXTRACT_ROLE_ARN"],
            },
        )
