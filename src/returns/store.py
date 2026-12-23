"""Claims in DynamoDB. One order has one claim, so a claim has the order's id.

OPEN -> APPROVED | REVIEW | REJECTED, REVIEW -> APPROVED, APPROVED -> REFUNDING -> CLOSED, or back to REVIEW.
`attempt` counts the approvals. A claim that failed once is refunded under a new reference the next time.
"""

import json
import os
from contextlib import suppress
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import ClientError

OPEN, APPROVED, REVIEW, REJECTED = "OPEN", "APPROVED", "REVIEW", "REJECTED"
REFUNDING, CLOSED = "REFUNDING", "CLOSED"
Claim = dict[str, Any]


def table() -> Any:
    return boto3.resource("dynamodb").Table(os.environ["CLAIMS_TABLE"])


def plain(item: dict[str, Any]) -> Claim:
    """boto3 reads numbers as Decimal; here they are all whole."""
    return {k: int(v) if isinstance(v, Decimal) else v for k, v in item.items()}


def create(claim: Claim) -> bool:
    try:
        table().put_item(Item=claim, ConditionExpression="attribute_not_exists(id)")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def get(claim_id: str) -> Claim | None:
    item = table().get_item(Key={"id": claim_id}, ConsistentRead=True).get("Item")
    return plain(item) if item else None


def change(
    claim_id: str,
    values: Claim,
    *,
    only: tuple[str, ...],
    attempt: int | None = None,
    without: str | None = None,
    remove: tuple[str, ...] = (),
    next_attempt: bool = False,
) -> Claim | None:
    """Write `values` if the claim is in one of the states `only`: the whole new claim, or None."""
    names = {f"#{k}": k for k in ("status", *values, *remove)}
    data: Claim = {f":{k}": v for k, v in values.items()} | {f":only{i}": s for i, s in enumerate(only)}
    update = "SET " + ", ".join(f"#{k} = :{k}" for k in values)
    where = f"#status IN ({', '.join(f':only{i}' for i in range(len(only)))})"
    if remove:
        update += " REMOVE " + ", ".join(f"#{k}" for k in remove)
    if next_attempt:
        update += " ADD attempt :one"
        data[":one"] = 1
    if attempt is not None:
        where += " AND attempt = :attempt"
        data[":attempt"] = attempt
    if without:
        where += f" AND attribute_not_exists({without})"
    try:
        answer = table().update_item(
            Key={"id": claim_id},
            UpdateExpression=update,
            ConditionExpression=where,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=data,
            ReturnValues="ALL_NEW",
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise
    return plain(answer["Attributes"])


def reference(claim: Claim) -> str:
    """The name of this attempt, for the workflow and for the payment provider."""
    return f"{claim['id']}.{claim['attempt']}"


def approve(claim_id: str, was: str, values: Claim) -> Claim | None:
    return change(claim_id, {**values, "status": APPROVED}, only=(was,), next_attempt=True)


def start_refund(claim: Claim) -> None:
    """Start the workflow of an approved claim. The same start again changes nothing: the name is taken."""
    states = boto3.client("stepfunctions")
    job = {k: claim[k] for k in ("id", "attempt", "sku", "qty", "refund_cents")}
    job["reference"] = reference(claim)
    with suppress(states.exceptions.ExecutionAlreadyExists):
        states.start_execution(
            stateMachineArn=os.environ["STATE_MACHINE_ARN"], name=job["reference"], input=json.dumps(job)
        )
