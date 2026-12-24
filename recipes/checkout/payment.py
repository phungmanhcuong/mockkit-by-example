"""The payment company.

The order's id goes along with each request: it charges and pays back once for each id.
"""

import json
import os
from functools import cache
from typing import Any

import boto3
import urllib3

from checkout.errors import Problem, Unavailable

Order = dict[str, Any]
http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=2, read=8), retries=False)


class Declined(Problem):
    status = 402


@cache
def api_key() -> str:
    name = os.environ["PAYMENT_KEY"]
    return str(boto3.client("ssm").get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"])


def post(path: str, order: Order, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    for _ in range(2):
        headers = {"authorization": f"Bearer {api_key()}", "idempotency-key": f"{order['pk']}{path}"}
        try:
            answer = http.request(
                "POST", os.environ["PAYMENT_URL"] + path, body=json.dumps(body), headers=headers
            )
        except urllib3.exceptions.HTTPError as e:
            raise Unavailable("the payment company does not answer") from e
        if answer.status != 401:
            break
        api_key.cache_clear()  # the key was changed: ask for the new one, once
    if answer.status == 401 or answer.status >= 500:
        raise Unavailable("the payment company has a problem")
    return answer.status, answer.json()


def charge(order: Order) -> None:
    status, answer = post("/charges", order, {"card": order["card"], "cents": order["price"]["total"]})
    if status not in (200, 201):
        raise Declined("the card was declined", reason=answer.get("reason", "unknown"))


def refund(order: Order) -> None:
    status, answer = post("/refunds", order, {"charge": f"{order['pk']}/charges"})
    if status not in (200, 201, 404):  # 404: this order was never charged
        raise Unavailable(f"no refund: {answer.get('reason', status)}")
