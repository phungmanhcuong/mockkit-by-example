"""Prices a few lines of a basket: 5 % off from 10 pieces, 10 % off from 50."""

import os
import time
from typing import Any

import boto3

KEEP_SECONDS = 300
_prices: dict[str, tuple[float, int]] = {}  # stays in memory between two calls of one Lambda environment


class UnknownProduct(Exception):
    pass


def handler(event: dict[str, Any], context: object) -> dict[str, list[int]]:
    return {"net_cents": [net(line["sku"], line["qty"]) for line in event["lines"]]}


def net(sku: str, qty: int) -> int:
    percent = 90 if qty >= 50 else 95 if qty >= 10 else 100
    return (price(sku) * qty * percent + 50) // 100


def price(sku: str) -> int:
    known = _prices.get(sku)
    if known and time.time() - known[0] < KEEP_SECONDS:
        return known[1]
    table = boto3.resource("dynamodb").Table(os.environ["PRICES_TABLE"])
    item = table.get_item(Key={"pk": sku}).get("Item")
    if item is None:
        raise UnknownProduct(sku)
    _prices[sku] = (time.time(), int(item["cents"]))
    return _prices[sku][1]
