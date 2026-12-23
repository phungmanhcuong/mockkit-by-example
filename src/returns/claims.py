"""A: POST /returns opens a claim and gives a link for the receipt.

POST /returns/{id}/approval is for the staff.
"""

import base64
import json
import os
import re
from typing import Any

import boto3
from botocore.config import Config

from . import store

ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
LINK_SECONDS = 900


class Refused(Exception):
    """The caller gets the status and the text."""


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    try:
        match event["routeKey"]:
            case "POST /returns":
                return _open(_body(event), event["requestContext"]["timeEpoch"] // 1000)
            case "POST /returns/{id}/approval":
                return _approve(event["pathParameters"]["id"])
        raise Refused(404, "no such route")
    except Refused as e:
        return _answer(e.args[0], {"error": e.args[1]})


def _open(body: dict[str, Any], now: int) -> dict[str, Any]:
    order_id, qty = body.get("order_id"), body.get("qty")
    if not isinstance(order_id, str) or not ID.fullmatch(order_id):
        raise Refused(400, "order_id must be the id of an order")
    if type(qty) is not int or not 1 <= qty <= 100:
        raise Refused(400, "qty must be a whole number from 1 to 100")
    order = (
        boto3.resource("dynamodb")
        .Table(os.environ["ORDERS_TABLE"])
        .get_item(Key={"pk": order_id})
        .get("Item")
    )
    if order is None:
        raise Refused(404, "no such order")
    if order["status"] != "SHIPPED":
        raise Refused(409, "the order is not shipped")
    bought = _invoice(order_id)
    claim = {"id": order_id, "status": store.OPEN, "qty": qty, "attempt": 0, "claimed_at": now, **bought}
    if store.create(claim):
        return _answer(201, _public(claim))
    saved = store.get(order_id)
    if saved is None or saved["qty"] != qty or saved["status"] != store.OPEN:
        raise Refused(409, "there is a claim for this order already")
    return _answer(200, _public(saved))  # asked again: a new link


def _invoice(order_id: str) -> dict[str, Any]:
    """What was bought, for how much, and when: the invoice is written when the order is shipped."""
    s3 = boto3.client("s3")
    try:
        found = s3.get_object(Bucket=os.environ["DOCUMENTS_BUCKET"], Key=f"invoices/{order_id}.json")
    except s3.exceptions.NoSuchKey:
        raise Refused(409, "the invoice is not written yet") from None
    invoice = json.loads(found["Body"].read())
    return {
        "sku": invoice["sku"],
        "bought_qty": invoice["qty"],
        "total_cents": invoice["total_cents"],
        "bought_at": int(found["LastModified"].timestamp()),
    }


def _approve(claim_id: str) -> dict[str, Any]:
    claim = store.approve(claim_id, store.REVIEW, {})
    if claim is None:
        claim = store.get(claim_id)
        if claim is None:
            raise Refused(404, "no such claim")
        if claim["status"] != store.APPROVED:
            raise Refused(409, f"the claim is {claim['status']}")
    store.start_refund(claim)  # also on a repeat: the first try may have stopped before this
    return _answer(200, {"id": claim_id, "status": claim["status"]})


def _public(claim: store.Claim) -> dict[str, Any]:
    s3 = boto3.client("s3", config=Config(signature_version="s3v4"))  # it names what it signs
    link = s3.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": os.environ["RECEIPTS_BUCKET"],
            "Key": f"receipts/{claim['id']}.pdf",
            "ContentType": "application/pdf",
        },
        ExpiresIn=LINK_SECONDS,
    )
    return {"id": claim["id"], "status": claim["status"], "upload": link}


def _body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or ""
    try:
        body = json.loads(base64.b64decode(raw) if event.get("isBase64Encoded") else raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise Refused(400, "the body must be a JSON object")
    return body


def _answer(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}
