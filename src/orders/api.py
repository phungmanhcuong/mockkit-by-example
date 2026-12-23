"""POST /orders and GET /orders/{id}, behind an API Gateway HTTP API (payload 2.0)."""

import base64
import json
import os
import re
import uuid
from typing import Any

import boto3

from . import store

SKU = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAX_QTY = 100
IDS = uuid.UUID("6f0f6c0e-6a51-4d0e-9d0c-3a8f3f0f6b1d")  # namespace of ids made from an Idempotency-Key


class BadRequest(Exception):
    """The caller's mistake; the text goes back to the caller."""


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    try:
        match event["routeKey"]:
            case "POST /orders":
                return _create(event)
            case "GET /orders/{id}":
                return _read(event["pathParameters"]["id"])
        return _answer(404, {"error": "no such route"})
    except BadRequest as e:
        return _answer(400, {"error": str(e)})


def _create(event: dict[str, Any]) -> dict[str, Any]:
    sku, qty = _order_in(event)
    key = event.get("headers", {}).get("idempotency-key")
    order = store.Order(id=str(uuid.uuid5(IDS, key) if key else uuid.uuid4()), sku=sku, qty=qty)
    created = store.create(order)
    if not created:
        saved = store.get(order.id)
        if saved is None or (saved.sku, saved.qty) != (sku, qty):
            return _answer(409, {"error": "this Idempotency-Key belongs to another order"})
        order = saved
    if (
        order.status == store.NEW
    ):  # also on a repeat: the first try may have stopped before the message was sent
        boto3.client("sqs").send_message(
            QueueUrl=os.environ["SHIP_QUEUE_URL"], MessageBody=json.dumps({"order_id": order.id})
        )
    return _answer(201 if created else 200, _public(order))


def _read(order_id: str) -> dict[str, Any]:
    order = store.get(order_id)
    return _answer(200, _public(order)) if order else _answer(404, {"error": "no such order"})


def _order_in(event: dict[str, Any]) -> tuple[str, int]:
    raw = event.get("body") or ""
    try:
        body = json.loads(base64.b64decode(raw) if event.get("isBase64Encoded") else raw)
    except ValueError:
        raise BadRequest("the body is not JSON") from None
    if not isinstance(body, dict):
        raise BadRequest("the body must be a JSON object")
    sku, qty = body.get("sku"), body.get("qty")
    if not isinstance(sku, str) or not SKU.fullmatch(sku):
        raise BadRequest("sku must be 1 to 40 of a-z, 0-9 and -")
    if type(qty) is not int or not 1 <= qty <= MAX_QTY:  # `type`: true is an int for isinstance
        raise BadRequest(f"qty must be a whole number from 1 to {MAX_QTY}")
    return sku, qty


def _public(order: store.Order) -> dict[str, Any]:
    shown = {"id": order.id, "sku": order.sku, "qty": order.qty, "status": order.status}
    return shown | {k: v for k, v in (("label", order.label), ("reason", order.reason)) if v}


def _answer(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}
