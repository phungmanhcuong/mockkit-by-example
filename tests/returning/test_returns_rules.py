"""Who gets money back: the rules alone, as tables. No AWS and no mock."""

from datetime import datetime, timedelta, timezone

import pytest

from returns import rules
from returns.rules import APPROVED, REJECTED, REVIEW, Receipt

ID = "0bf2d7f1-d9f7-5fe0-b3a2-b6610e1e7a89"
OTHER = "910c4064-c533-5218-82fa-751fa84359c6"
SGT = timezone(timedelta(hours=8))


def at(text, zone=SGT):
    return int(datetime.fromisoformat(text).replace(tzinfo=zone).timestamp())


def claim(**values):
    bought = at("2026-11-01 12:00")
    base = {"id": ID, "qty": 1, "bought_qty": 2, "total_cents": 8400, "bought_at": bought}
    return {**base, "claimed_at": bought + 86400, **values}


def receipt(orders=(ID,), totals=(8400,), sure=99.0):
    return Receipt(frozenset(orders), frozenset(totals), sure)


@pytest.mark.parametrize(
    ("bought", "claimed", "status"),
    [
        ("2026-11-01 00:00", "2026-11-01 00:01", APPROVED),
        ("2026-11-01 00:00", "2026-12-01 23:59", APPROVED),  # day 30, to its last minute
        ("2026-11-01 23:59", "2026-12-02 00:00", REJECTED),  # day 31, though only 30 days and a minute later
        ("2026-02-01 12:00", "2026-03-03 12:00", APPROVED),  # February has 28 days
        ("2026-02-01 12:00", "2026-03-04 12:00", REJECTED),
        ("2026-12-20 12:00", "2027-01-19 12:00", APPROVED),  # over New Year
    ],
)
def test_thirty_days_are_counted_as_days(bought, claimed, status):
    found = rules.decide(claim(bought_at=at(bought), claimed_at=at(claimed)), receipt())
    assert found.status == status


def test_the_day_is_that_of_the_shop_not_utc():
    """17:00 UTC on the 1st is the 2nd in Singapore, so the last day ends there on 2 December at 16:00 UTC."""
    utc = timezone.utc  # noqa: UP017
    bought, claimed = at("2026-11-01 17:00", utc), at("2026-12-02 15:59", utc)
    assert rules.decide(claim(bought_at=bought, claimed_at=claimed), receipt()).status == APPROVED
    assert rules.decide(claim(bought_at=bought, claimed_at=claimed + 60), receipt()).status == REJECTED


@pytest.mark.parametrize(
    ("qty", "bought", "total", "refund"),
    [(1, 2, 8400, 4200), (2, 2, 8400, 8400), (1, 3, 5700, 1900), (3, 3, 5700, 5700)],
)
def test_the_refund_is_for_the_pieces_that_come_back(qty, bought, total, refund):
    found = rules.decide(claim(qty=qty, bought_qty=bought, total_cents=total), receipt(totals=(total,)))
    assert (found.status, found.refund_cents) == (APPROVED, refund)


@pytest.mark.parametrize(
    ("found", "reason"),
    [
        (None, "cannot be read"),
        (Receipt(frozenset(), frozenset(), 0.0), "cannot be read"),
        (receipt(sure=89.9), "hard to read"),
        (receipt(orders=(OTHER,)), "not (only) for this order"),
        (receipt(orders=(ID, OTHER)), "not (only) for this order"),
        (receipt(orders=()), "not (only) for this order"),
        (receipt(totals=(8401,)), "another total"),
        (receipt(totals=(8400, 1900)), "another total"),
    ],
    ids=["failed", "nothing", "blurred", "foreign", "two-receipts", "no-order", "other-total", "two-totals"],
)
def test_a_doubtful_receipt_goes_to_a_person(found, reason):
    decision = rules.decide(claim(), found)
    assert decision.status == REVIEW
    assert reason in decision.reasons[0]
    assert decision.refund_cents == 4200  # what the person would approve


def test_all_doubts_are_named():
    found = rules.decide(claim(), receipt(orders=(OTHER,), totals=(1,), sure=10))
    assert len(found.reasons) == 3


@pytest.mark.parametrize(("total", "status"), [(49_999, APPROVED), (50_000, REVIEW)])
def test_a_large_amount_needs_a_person(total, status):
    found = rules.decide(claim(qty=1, bought_qty=1, total_cents=total), receipt(totals=(total,)))
    assert found.status == status


def test_what_is_certain_beats_what_is_doubtful():
    """Too many pieces and an unreadable receipt: no person needs to look at it. And nothing is paid."""
    found = rules.decide(claim(qty=3), None)
    assert (found.status, found.refund_cents) == (REJECTED, 0)
    assert found.reasons == ("more pieces than were bought",)


@pytest.mark.parametrize(
    ("line", "orders", "totals"),
    [
        (f"Order: {ID}", {ID}, set()),
        (f"ORDER NO. {ID.upper()}", {ID}, set()),
        (f"Reorder {ID}", set(), set()),
        ("Total: 84.00", set(), {8400}),
        ("TOTAL SGD 1,084.50", set(), {108450}),
        ("Total S$ 1084.50", set(), {108450}),
        ("Subtotal: 80.00", set(), set()),
        ("Total items: 2", set(), set()),
        ("Total: 84,00", set(), set()),
    ],
)
def test_lines_of_a_receipt(line, orders, totals):
    found = rules.read([(line, 95.0)])
    assert (found.orders, found.totals) == (orders, totals)


def test_only_the_lines_that_count_make_a_receipt_hard_to_read():
    lines = [("smudge", 5.0), (f"Order: {ID}", 97.0), ("Total: 84.00", 93.0)]
    assert rules.read(lines).sure == 93.0
