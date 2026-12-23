"""The payment provider's web API. Its key is in Secrets Manager and is rotated there."""

import os
from functools import cache
from typing import Any

import boto3
import urllib3

_http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=3, read=10), retries=False)

PENDING, PAID, DECLINED = "pending", "paid", "declined"


class Unavailable(Exception):
    """Not this time; the workflow tries again."""


class CannotCancel(Exception):
    """The money is gone; a person must look at it."""


@cache
def _key() -> str:
    return str(
        boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["PAYMENT_SECRET"])["SecretString"]
    )


def refund(reference: str, cents: int) -> str:
    """Ask for a refund: pending, paid or declined. The same reference again is the same refund."""
    status, body = _post("/v1/refunds", reference, {"reference": reference, "amount_cents": cents})
    if status == 422:
        return DECLINED
    if status in (200, 201) and isinstance(body, dict) and body.get("status") in (PENDING, PAID, DECLINED):
        return str(body["status"])
    raise Unavailable(f"status {status}")


def cancel(reference: str) -> None:
    status, _ = _post(f"/v1/refunds/{reference}/cancel", f"{reference}-cancel", {})
    if status == 409:
        raise CannotCancel(reference)
    if status not in (200, 404):  # 404: our request never reached them, so there is nothing to cancel
        raise Unavailable(f"status {status}")


def _post(path: str, key: str, body: dict[str, Any]) -> tuple[int, Any]:
    answer = _send(path, key, body)
    if answer.status == 401:  # the key was rotated since we read it
        _key.cache_clear()
        answer = _send(path, key, body)
    try:
        return answer.status, answer.json()
    except ValueError:
        return answer.status, None


def _send(path: str, key: str, body: dict[str, Any]) -> urllib3.BaseHTTPResponse:
    headers = {"authorization": f"Bearer {_key()}", "idempotency-key": key}
    try:
        return _http.request("POST", os.environ["PAYMENT_URL"] + path, json=body, headers=headers)
    except urllib3.exceptions.HTTPError as e:
        raise Unavailable(f"no answer: {type(e).__name__}") from e
