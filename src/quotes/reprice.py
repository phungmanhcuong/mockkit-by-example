"""Every night: prices all quotes again. A long list does not fit into one run, so the function stops in time
and calls itself with the rest."""

import logging
import os
from typing import Any

import boto3

from . import call, pricing

log = logging.getLogger()
log.setLevel(logging.INFO)

SPARE_MS = 100_000  # one quote may take this long: two calls, each three tries of 15 s
# Lambda itself stops a function that calls itself after about 16 calls and drops the rest without an error:
# https://docs.aws.amazon.com/lambda/latest/dg/invocation-recursion.html
MAX_RUNS = 12


class TooManyRuns(Exception):
    pass


def handler(event: dict[str, Any], context: Any) -> None:
    run, after = event.get("run", 1), event.get("after")
    if run > MAX_RUNS:
        raise TooManyRuns(f"{MAX_RUNS} runs were not enough; the quotes after {after} have old prices")
    table = boto3.resource("dynamodb").Table(os.environ["QUOTES_TABLE"])
    while True:
        start = {"ExclusiveStartKey": {"id": after}} if after else {}
        page = table.scan(Limit=25, ConsistentRead=True, **start)
        for item in page["Items"]:
            if context.get_remaining_time_in_millis() < SPARE_MS:
                call.tell(context.function_name, {"run": run + 1, "after": after})
                return
            reprice(item)
            after = item["id"]
        if "LastEvaluatedKey" not in page:
            return
        after = page["LastEvaluatedKey"]["id"]


def reprice(item: dict[str, Any]) -> None:
    lines = [{"sku": line["sku"], "qty": int(line["qty"])} for line in item["lines"]]
    try:
        price = pricing.total(item["country"], lines)
    except call.Failed as e:  # a product we no longer sell: the other quotes must not wait for it
        log.warning("quote %s keeps its price: %s", item["id"], e)
        return
    if price != {"net_cents": item["net_cents"], "tax_cents": item["tax_cents"]}:
        new = {"id": item["id"], "version": int(item["version"]) + 1, "country": item["country"]}
        call.tell(os.environ["AUDIT_FUNCTION"], {**new, "lines": lines, **price})
