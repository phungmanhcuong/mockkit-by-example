"""What the customer sent. After `parse` no other file has to look at types or lengths again."""

import json
from dataclasses import dataclass
from typing import Any

from checkout.errors import Problem
from checkout.pricing import TAX

MAX_LINES, MAX_QTY = 20, 99


class Invalid(Problem):
    status = 400


@dataclass(frozen=True)
class Basket:
    lines: tuple[tuple[str, int], ...]
    country: str
    card: str
    voucher: str | None
    shown: int  # the total the customer saw


def text(value: Any, name: str, longest: int = 50) -> str:
    if not isinstance(value, str) or not 0 < len(value.strip()) <= longest:
        raise Invalid(f"{name}: 1 to {longest} characters")
    return value.strip()


def whole(value: Any, name: str, highest: int) -> int:
    if type(value) is not int or not 0 < value <= highest:  # `True` is an int, too
        raise Invalid(f"{name}: a whole number from 1 to {highest}")
    return value


def parse(body: str | None) -> Basket:
    try:
        sent = json.loads(body or "")
    except ValueError:
        raise Invalid("not JSON") from None
    if not isinstance(sent, dict) or not isinstance(sent.get("lines"), list) or not sent["lines"]:
        raise Invalid("lines: at least one")
    wanted: dict[str, int] = {}
    for line in sent["lines"]:
        if not isinstance(line, dict):
            raise Invalid("lines: sku and qty")
        sku = text(line.get("sku"), "sku").lower()
        wanted[sku] = wanted.get(sku, 0) + whole(
            line.get("qty"), "qty", MAX_QTY
        )  # the same thing twice is one line
    if len(wanted) > MAX_LINES or max(wanted.values()) > MAX_QTY:
        raise Invalid(f"at most {MAX_LINES} things, {MAX_QTY} of each")
    country = text(sent.get("country"), "country", 2).upper()
    if country not in TAX:
        raise Invalid(f"we do not sell to {country}")
    voucher = text(sent["voucher"], "voucher").upper() if sent.get("voucher") else None
    shown = whole(sent.get("total"), "total", 10**9)
    return Basket(tuple(sorted(wanted.items())), country, text(sent.get("card"), "card", 100), voucher, shown)
