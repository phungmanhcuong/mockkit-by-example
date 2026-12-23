"""The IAM policies of terraform/policies, with the names the tests use: mockkit refuses all other calls."""

import json
from pathlib import Path
from string import Template
from typing import Any

POLICIES = Path(__file__).resolve().parents[1] / "terraform/policies"
ARN = "arn:aws:{}:us-east-1:123456789012:{}"


def policy(*names: str) -> dict[str, Any]:
    """The policy of one function, or of several together for a test that runs a chain of them."""
    statements: list[dict[str, Any]] = []
    for name in names:
        text = Template((POLICIES / f"{name}.json.tftpl").read_text(encoding="utf-8")).substitute(
            table_arn=ARN.format("dynamodb", "table/orders"),
            prices_arn=ARN.format("dynamodb", "table/prices"),
            queue_arn=ARN.format("sqs", "ship"),
            failures_arn=ARN.format("sqs", "failures"),
            bus_arn=ARN.format("events", "event-bus/orders"),
            bucket_arn="arn:aws:s3:::documents",
            parameter_arn=ARN.format("ssm", "parameter/carrier-token"),
            mail_identity_arn=ARN.format("ses", "identity/*"),
            log_group_arn=ARN.format("logs", f"log-group:/aws/lambda/{name}"),
        )
        statements += [{k: v for k, v in s.items() if k != "Sid"} for s in json.loads(text)["Statement"]]
    return {"Version": "2012-10-17", "Statement": statements}


def change(role: dict[str, Any], action: str, resource: str | None = None) -> dict[str, Any]:
    """A copy of the role without `action`; or, with `resource`, with `action` allowed only there."""
    statements = []
    for statement in role["Statement"]:
        kept = [a for a in actions(statement) if a != action]
        statements += [{**statement, "Action": kept}] if kept else []
    if resource:
        statements.append({"Effect": "Allow", "Action": action, "Resource": resource})
    return {**role, "Statement": statements}


def actions(statement: dict[str, Any]) -> list[str]:
    return [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]
