"""Ships the orders of the queue. SQS may deliver a message twice, so an order that is done is left alone."""

import json
import logging
from typing import Any

from . import carrier, store

log = logging.getLogger()
log.setLevel(logging.INFO)


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    failed = []
    for record in event["Records"]:
        try:
            ship(json.loads(record["body"])["order_id"])
        except Exception:  # one bad message must not bring the rest of the batch back
            log.exception("message %s goes back to the queue", record["messageId"])
            failed.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failed}


def ship(order_id: str) -> None:
    order = store.get(order_id)
    if order is None:
        raise LookupError(f"no order {order_id}")
    if order.status != store.NEW:
        return
    try:
        label = carrier.buy_label(order.id, order.sku, order.qty)
    except carrier.Refused as e:
        store.finish(order.id, store.REJECTED, reason=str(e))
        return
    store.finish(order.id, store.SHIPPED, label=label)
