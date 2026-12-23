"""The policies of terraform/policies/quotes, with the names the tests use."""

import json
from pathlib import Path
from string import Template
from typing import Any

from roles import ARN

POLICIES = Path(__file__).resolve().parents[2] / "terraform/policies/quotes"
NAMES = {
    "prices_arn": ARN.format("dynamodb", "table/prices"),
    "quotes_arn": ARN.format("dynamodb", "table/quotes"),
    "failures_arn": ARN.format("sqs", "failures"),
    "discount_arn": ARN.format("lambda", "function:discount"),
    "tax_live_arn": ARN.format("lambda", "function:tax:live"),
    "audit_arn": ARN.format("lambda", "function:audit"),
    "reprice_arn": ARN.format("lambda", "function:reprice"),
}


def policy(name: str) -> dict[str, Any]:
    text = (POLICIES / f"{name}.json.tftpl").read_text(encoding="utf-8")
    logs = ARN.format("logs", f"log-group:/aws/lambda/{name}")
    return json.loads(Template(text).substitute(NAMES, log_group_arn=logs))
