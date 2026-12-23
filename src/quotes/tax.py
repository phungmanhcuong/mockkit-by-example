"""Works out the tax. Needs no other service, so it is the easiest function to test."""

import json
import os
from typing import Any


class UnknownCountry(Exception):
    pass


def handler(event: dict[str, Any], context: object) -> dict[str, int]:
    rates = json.loads(os.environ["TAX_PERCENT"])
    if event["country"] not in rates:
        raise UnknownCountry(event["country"])
    return {"tax_cents": round_half_up(event["net_cents"] * rates[event["country"]], 100)}


def round_half_up(value: int, by: int) -> int:
    return (value + by // 2) // by
