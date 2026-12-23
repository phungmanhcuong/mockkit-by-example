"""Who gets money back. No AWS here: a claim and the lines of its receipt go in, a decision comes out."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

DAYS = 30
SURE = 90.0  # percent; below it a person reads the receipt
LARGE = 50_000  # cents; from here on a person decides
SHOP = timezone(timedelta(hours=8))  # days end at midnight in Singapore

APPROVED, REJECTED, REVIEW = "APPROVED", "REJECTED", "REVIEW"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
ORDER = re.compile(rf"\border\b(?:\s+(?:no|number|id)\b)?\W*({UUID})", re.IGNORECASE)
TOTAL = re.compile(r"^\W*total\b\D*?(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Receipt:
    orders: frozenset[str]
    totals: frozenset[int]  # cents
    sure: float  # of the line that was hardest to read


@dataclass(frozen=True)
class Decision:
    status: str
    reasons: tuple[str, ...]
    refund_cents: int = 0


def read(lines: Iterable[tuple[str, float]]) -> Receipt:
    """Order numbers and totals, wherever they stand. Other lines do not count, not even as hard to read."""
    orders, totals, sure = set(), set(), []
    for text, confidence in lines:
        if found := ORDER.search(text):
            orders.add(found[1].lower())
        elif found := TOTAL.search(text):
            totals.add(int(found[1].replace(",", "")) * 100 + int(found[2]))
        else:
            continue
        sure.append(confidence)
    return Receipt(frozenset(orders), frozenset(totals), min(sure, default=0.0))


def decide(claim: dict[str, Any], receipt: Receipt | None) -> Decision:
    """What is certain rejects a claim, what is doubtful goes to a person. None: the receipt is unreadable."""
    no = []
    if _day(claim["claimed_at"]) - _day(claim["bought_at"]) > timedelta(days=DAYS):
        no.append(f"more than {DAYS} days after buying")
    if claim["qty"] > claim["bought_qty"]:
        no.append("more pieces than were bought")
    if no:
        return Decision(REJECTED, tuple(no))
    refund = claim["total_cents"] * claim["qty"] // claim["bought_qty"]
    doubts = _doubts(claim, receipt)
    if refund >= LARGE:
        doubts.append("a large amount")
    return Decision(REVIEW if doubts else APPROVED, tuple(doubts), refund)


def _doubts(claim: dict[str, Any], receipt: Receipt | None) -> list[str]:
    if receipt is None or not (receipt.orders or receipt.totals):
        return ["the receipt cannot be read"]
    doubts = []
    if receipt.sure < SURE:
        doubts.append("the receipt is hard to read")
    if receipt.orders != {claim["id"]}:
        doubts.append("the receipt is not (only) for this order")
    if receipt.totals != {claim["total_cents"]}:
        doubts.append("the receipt has another total")
    return doubts


def _day(seconds: int) -> datetime:
    local = datetime.fromtimestamp(seconds, UTC).astimezone(SHOP)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)
