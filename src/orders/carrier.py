"""The carrier's web API, which sells shipping labels."""

import os
from functools import cache

import boto3
import urllib3

_http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=3, read=10), retries=False)


class Refused(Exception):
    """The carrier will not ship this order; trying again changes nothing."""


class Unavailable(Exception):
    """The carrier did not do it this time; the queue brings the message back."""


@cache  # once per Lambda environment
def _token() -> str:
    answer = boto3.client("ssm").get_parameter(
        Name=os.environ["CARRIER_TOKEN_PARAMETER"], WithDecryption=True
    )
    return str(answer["Parameter"]["Value"])


def buy_label(order_id: str, sku: str, qty: int) -> str:
    """The label's number. With the Idempotency-Key, a second call for an order returns the same label."""
    try:
        answer = _http.request(
            "POST",
            os.environ["CARRIER_URL"] + "/v1/labels",
            json={"order_id": order_id, "sku": sku, "qty": qty},
            headers={"authorization": f"Bearer {_token()}", "idempotency-key": order_id},
        )
    except urllib3.exceptions.HTTPError as e:
        raise Unavailable(f"no answer: {type(e).__name__}") from e
    if answer.status == 422:
        raise Refused(str(answer.json()["error"]))
    if answer.status not in (200, 201):  # also 401 and 429: our problem or a moment's, not the order's
        raise Unavailable(f"status {answer.status}")
    return str(answer.json()["label"])
