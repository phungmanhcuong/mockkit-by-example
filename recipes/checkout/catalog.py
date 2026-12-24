"""Prices and weights, from the table `products`."""

import os
import time
from typing import Any

import boto3

from checkout.errors import Problem, Unavailable


class Unknown(Problem):
    status = 404


def look_up(skus: list[str]) -> dict[str, dict[str, int]]:
    """DynamoDB may leave some of the keys out and name them: `UnprocessedKeys` is not the same as "not
    there"."""
    table = os.environ["PRODUCTS_TABLE"]
    left: dict[str, Any] = {table: {"Keys": [{"pk": sku} for sku in skus]}}
    found: dict[str, dict[str, int]] = {}
    for attempt in range(4):
        if attempt:
            time.sleep(0.05 * 2**attempt)
        answer = boto3.resource("dynamodb").batch_get_item(RequestItems=left)
        for item in answer["Responses"].get(table, []):
            found[item["pk"]] = {"cents": int(item["cents"]), "grams": int(item["grams"])}
        left = answer.get("UnprocessedKeys", {})
        if not left:
            break
    else:
        raise Unavailable("the shop is busy")
    if missing := [sku for sku in skus if sku not in found]:
        raise Unknown("no such product", skus=missing)
    return found
