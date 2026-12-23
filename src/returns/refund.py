"""D: ask for the money back. The workflow then waits until somebody hands in its task token.

The provider's call (webhook.py) can come before our own request has returned, or between two tries.
Each try has its own token. So both sides write to the claim and read the other's part in one step.
Whoever is second has both the token and the result, and signals the workflow.
"""

import json
import logging
from typing import Any

import boto3

from . import payment, store

log = logging.getLogger()


class Outdated(Exception):
    """The claim has moved on; this attempt must not pay."""


def handler(event: dict[str, Any], context: object) -> None:
    job = event["claim"]
    claim = store.change(
        job["id"],
        {"status": store.REFUNDING, "token": event["token"]},
        only=(store.APPROVED, store.REFUNDING),
        attempt=job["attempt"],
    )
    if claim is None:
        raise Outdated(job["reference"])
    if "refund" not in claim:
        result = payment.refund(job["reference"], job["refund_cents"])
        if result == payment.PENDING:
            return
        # None: the provider's own call was faster; its result is on the claim, unless the claim moved on
        claim = save(job["id"], job["attempt"], result) or store.get(job["id"]) or claim
        if "refund" not in claim:
            raise Outdated(job["reference"])
    signal(claim)


def save(claim_id: str, attempt: int, result: str) -> store.Claim | None:
    """The first result counts. None: there is one, or the claim is not waiting for one."""
    return store.change(
        claim_id, {"refund": result}, only=(store.REFUNDING,), attempt=attempt, without="refund"
    )


def signal(claim: store.Claim) -> None:
    states = boto3.client("stepfunctions")
    try:
        states.send_task_success(taskToken=claim["token"], output=json.dumps({"status": claim["refund"]}))
    except (states.exceptions.TaskTimedOut, states.exceptions.InvalidToken) as e:
        log.info("%s: %s; the next try will read the result", claim["id"], type(e).__name__)
