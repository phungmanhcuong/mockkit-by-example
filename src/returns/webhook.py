"""E: the payment provider calls us: a refund is paid or declined. The route is open to the internet.

Only the signature says who calls: `payment-signature: t=<seconds>,v1=<hex>`, an HMAC-SHA256 of
"<seconds>.<body>".
The key never leaves KMS. The provider repeats a call until it gets a 2xx, and does not keep the order.
"""

import base64
import json
import logging
import os
import re
from typing import Any

import boto3
from botocore.exceptions import ClientError

from . import news, payment, refund, store

log = logging.getLogger()
SIGNATURE = re.compile(r"t=(\d{1,12}),v1=([0-9a-f]{64})")
MAX_AGE = 300  # seconds
MAX_BYTES = 4096  # what KMS takes


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    raw = event.get("body") or ""
    body = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    now = event["requestContext"]["timeEpoch"] // 1000
    try:
        if not _is_signed(event["headers"].get("payment-signature", ""), body, now):
            return {"statusCode": 401}
    except ClientError:
        log.exception("KMS did not answer")
        return {"statusCode": 503}  # they call again
    call = json.loads(body)
    if call["status"] in (payment.PAID, payment.DECLINED):
        _finished(call["reference"], call["status"])
    return {"statusCode": 204}


def _is_signed(header: str, body: bytes, now: int) -> bool:
    found = SIGNATURE.fullmatch(header)
    if not found or abs(now - int(found[1])) > MAX_AGE:
        return False
    message = found[1].encode() + b"." + body
    if len(message) > MAX_BYTES:
        return False
    kms = boto3.client("kms")
    try:
        kms.verify_mac(
            KeyId=os.environ["WEBHOOK_KEY"],
            MacAlgorithm="HMAC_SHA_256",
            Message=message,
            Mac=bytes.fromhex(found[2]),
        )
    except kms.exceptions.KMSInvalidMacException:
        return False
    return True


def _finished(reference: str, result: str) -> None:
    claim_id, _, attempt = reference.rpartition(".")
    claim = refund.save(claim_id, int(attempt), result)
    if claim is None:
        claim = store.get(claim_id)
        same = claim and claim["attempt"] == int(attempt) and claim.get("refund") == result
        if not claim or not same:  # after the undo, or the opposite of what they said before
            news.publish("late", claim_id, reference=reference, result=result)
            return
        if claim["status"] != store.REFUNDING:
            return
    refund.signal(claim)
