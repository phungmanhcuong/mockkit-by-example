"""The policies of terraform/policies/returns, with the names the tests use."""

import json
from pathlib import Path
from string import Template
from typing import Any

from roles import ARN

POLICIES = Path(__file__).resolve().parents[2] / "terraform/policies/returns"
ARNS = {
    "claims_arn": ARN.format("dynamodb", "table/claims"),
    "stock_arn": ARN.format("dynamodb", "table/stock"),
    "figures_arn": ARN.format("dynamodb", "table/figures"),
    "orders_arn": ARN.format("dynamodb", "table/orders"),
    "documents_arn": "arn:aws:s3:::documents",
    "receipts_arn": "arn:aws:s3:::receipts",
    "news_arn": ARN.format("sns", "news"),
    "workflow_arn": ARN.format("states", "stateMachine:refund"),
    "textract_role_arn": "arn:aws:iam::123456789012:role/textract",
    "payment_secret_arn": ARN.format("secretsmanager", "secret:payment-key-AbCdEf"),
    "webhook_key_arn": ARN.format("kms", "key/webhook"),
    "figures_stream_arn": ARN.format("kinesis", "stream/returns"),
    "partner_role_arn": "arn:aws:iam::111122223333:role/returns-in",
    "partner_queue_arn": ARN.format("sqs", "partner"),
    "failures_arn": ARN.format("sqs", "failures"),
    "mail_identity_arn": ARN.format("ses", "identity/*"),
}
# What the partner's role allows. It belongs to the partner, so it is not in our Terraform.
PARTNER = {"Effect": "Allow", "Action": "s3:PutObject", "Resource": "arn:aws:s3:::partner/incoming/*"}


# What our role for Textract allows (aws_iam_role_policy.textract).
TEXTRACT = {"Effect": "Allow", "Action": "sns:Publish", "Resource": ARN.format("sns", "texts")}


def policy(*names: str, textract: bool = False) -> dict[str, Any]:
    """The policy of one function, or of several together."""
    statements: list[dict[str, Any]] = [TEXTRACT] if textract else []
    for name in names:
        text = Template((POLICIES / f"{name}.json.tftpl").read_text(encoding="utf-8")).substitute(
            ARNS, log_group_arn=ARN.format("logs", f"log-group:/aws/lambda/returns-{name}")
        )
        statements += [{k: v for k, v in s.items() if k != "Sid"} for s in json.loads(text)["Statement"]]
        statements += [PARTNER] if name == "partner" else []
    return {"Version": "2012-10-17", "Statement": statements}
