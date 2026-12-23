"""POST /quotes: prices a basket. Answers in the one format that every HTTP front door of Lambda takes."""

import base64
import json
import logging
import os
import re
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from . import call, pricing

log = logging.getLogger()
log.setLevel(logging.INFO)

SKU = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAX_LINES = 200  # keeps every payload far below Lambda's 1 MB for a call that nobody waits for
THE_CALLERS_MISTAKE = {"UnknownProduct": "no such product", "UnknownCountry": "we do not sell to"}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    try:
        country, lines = basket(event)
    except (ValueError, KeyError, TypeError):
        return answer(400, {"error": 'send {"country": "DE", "lines": [{"sku": "kettle", "qty": 2}]}'})
    try:
        price = pricing.total(country, lines)
    except call.Failed as e:
        if e.kind in THE_CALLERS_MISTAKE:
            return answer(400, {"error": f"{THE_CALLERS_MISTAKE[e.kind]}: {e.message}"})
        log.exception("no quote")
        return answer(502, {"error": "no price at the moment"})
    except (ClientError, BotoCoreError):  # not even called: throttled, not allowed, no connection
        log.exception("no quote")
        return answer(503, {"error": "too busy, try again"}, **{"retry-after": "5"})
    quote = {"id": context.aws_request_id, "version": 1, "country": country, "lines": lines, **price}
    try:
        call.tell(os.environ["AUDIT_FUNCTION"], quote)
    except (ClientError, BotoCoreError):  # the customer gets the price all the same
        log.exception("quote %s is not on record", quote["id"])
    return answer(200, {"id": quote["id"], **price, "total_cents": price["net_cents"] + price["tax_cents"]})


def basket(event: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    raw = event.get("body") or ""
    body = json.loads(base64.b64decode(raw) if event.get("isBase64Encoded") else raw)
    lines = [{"sku": line["sku"], "qty": line["qty"]} for line in body["lines"]]
    if not isinstance(body["country"], str) or not 1 <= len(lines) <= MAX_LINES:
        raise ValueError
    for line in lines:
        if not SKU.fullmatch(line["sku"]) or type(line["qty"]) is not int or not 1 <= line["qty"] <= 1000:
            raise ValueError
    return body["country"], lines


def answer(status: int, body: dict[str, Any], **headers: str) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", **headers},
        "body": json.dumps(body),
        "isBase64Encoded": False,  # a load balancer wants to be told
    }
