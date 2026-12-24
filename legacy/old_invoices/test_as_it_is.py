"""Step 1: what the job does today, seen from outside. Nobody asked yet whether it is right.

The tests know only `lambda_handler`, the tables, the bank and the report. So they hold for the old code and
for the tidy one, and they are what makes cleaning safe. `test_odd_...` is what somebody should decide about.
"""

import importlib
from datetime import date, timedelta

import boto3
import pytest

BANK = "https://pay.oldbank.example"
pytestmark = pytest.mark.mockkit("mocks/shop.json", hosts=[BANK], weather="calm")


@pytest.fixture(params=["app", "tidy"])
def job(request, mockkit):
    """`job(event)` runs the old code, and in a second test the tidy one. Loaded anew: both remember."""
    module = importlib.reload(importlib.import_module(f"old_invoices.{request.param}"))
    return lambda event=None: module.lambda_handler(event or {}, None)


@pytest.fixture
def invoices(mockkit):
    """`invoices(("i-1", 31, 100), ...)`: number, days late, amount, and what is special about it."""

    def write(*rows):
        for pk, days, amount, *more in rows:
            due = (date(2026, 12, 24) - timedelta(days=days)).isoformat()
            item = {"pk": pk, "status": "OPEN", "customer": "ann", "due": due, "amount": str(amount)}
            boto3.resource("dynamodb").Table("invoices").put_item(Item=item | dict(*more))

    return write


@pytest.fixture
def bank(mockkit):
    """`bank(503, 200)`: the bank's answers in this order, the last one for ever."""

    def answers(*statuses):
        stubs = [{"method": "POST", "path": "/v1/charges", "status": s, "json": {}} for s in statuses]
        mockkit.load_doc({"http": [{**s, "times": 1} for s in stubs[:-1]] + stubs[-1:]})

    return answers


@pytest.fixture
def charged(mockkit):
    return lambda: [
        (c.request["json"]["invoice"], c.request["json"]["amount"]) for c in mockkit.calls if c.kind == "http"
    ]


def status(mockkit):
    return {i["pk"]: i["status"] for i in mockkit.items("invoices")}


def test_the_usual_night(job, invoices, bank, charged, mockkit):
    bank(200)
    invoices(
        ("i-1", 1, 100),
        ("i-2", 31, 100),
        ("i-3", 61, 1000, {"customer": "udo"}),
        ("i-4", 90, 50, {"customer": "vera"}),
    )
    assert job() == {"ok": 4, "skip": 0, "err": 0, "sum": 1305.0, "last_error": None}
    assert sorted(charged()) == [("i-1", 100.0), ("i-2", 110.0), ("i-3", 1040.0), ("i-4", 55.0)]
    assert status(mockkit) == dict.fromkeys(("i-1", "i-2", "i-3", "i-4"), "PAID")
    (report,) = mockkit.objects("reports").items()
    assert report[0] == "invoices/20261224.csv"
    assert sorted(report[1].splitlines()) == [
        "i-1;Ann;100.00",
        "i-2;Ann;110.00",
        "i-3;Udo;1040.00",
        "i-4;Vera;55.00",
    ]


@pytest.mark.parametrize(
    "days, amount, customer, total",
    [
        (7, 100, "ann", 100),
        (8, 100, "ann", 105),
        (30, 1000, "ann", 1005),
        (31, 1000, "ann", 1050),
        (60, 1000, "ann", 1050),
        (61, 100, "ann", 125),
        (61, 1000, "ann", 1100),
        (31, 1000, "udo", 1040),
        (30, 1000, "vera", 1000),
        (31, 1000, "vera", 1005),
    ],
)
def test_each_limit_of_the_fee(job, invoices, bank, charged, days, amount, customer, total):
    bank(200)
    invoices(("i-1", days, amount, {"customer": customer}))
    job()
    assert charged() == [("i-1", total)]


def test_who_is_left_alone(job, invoices, charged, mockkit):
    invoices(
        ("paid", 9, 1, {"status": "PAID"}), ("held", 9, 1, {"hold": True}), ("today", 0, 1), ("later", -5, 1)
    )
    assert job() == {"ok": 0, "skip": 4, "err": 0, "sum": 0, "last_error": None}
    assert charged() == []
    assert mockkit.objects("reports") == {}


def test_force_takes_the_money_before_it_is_due(job, invoices, bank, charged):
    bank(200)
    invoices(("later", -5, 20), ("paid", 9, 1, {"status": "PAID"}))
    job({"force": True})
    assert charged() == [("later", 20.0)]


def test_the_bank_is_busy(job, invoices, bank, charged, waits):
    bank(503, 503, 200)
    invoices(("i-1", 1, 100))
    assert job()["ok"] == 1
    assert len(charged()) == 3
    assert waits == [2, 2]


def test_the_bank_stays_busy(job, invoices, bank, charged, mockkit):
    bank(503)
    invoices(("i-1", 1, 100))
    assert job() == {"ok": 0, "skip": 0, "err": 1, "sum": 0, "last_error": 503}
    assert len(charged()) == 3
    assert status(mockkit) == {"i-1": "OPEN"}


def test_odd_a_bank_that_says_201_is_asked_again_every_night(job, invoices, bank, charged, mockkit):
    """201 is a success, too. The job takes it for an error, and the customer pays twice."""
    bank(201)
    invoices(("i-1", 1, 100))
    job()
    job()
    assert status(mockkit) == {"i-1": "OPEN"}
    assert len(charged()) == 2
    first, second = (c.request["json"]["ref"] for c in mockkit.calls if c.kind == "http")
    assert first != second  # so the bank cannot know that it is the same charge


def test_odd_only_the_first_page_is_billed(job, bank, charged, mockkit):
    """DynamoDB gives at most 1 MB at once and says where to go on. The job never looks."""
    bank(200)
    item = {"pk": "i-1", "status": "OPEN", "customer": "ann", "due": "2026-12-23", "amount": "1"}
    page = {"Items": [item], "LastEvaluatedKey": {"pk": "i-1"}}
    mockkit.load_doc({"aws": [{"service": "dynamodb", "operation": "Scan", "plain": True, "response": page}]})
    assert job()["ok"] == 1


def test_odd_an_error_is_reported_for_ever(job, invoices, bank):
    """A warm Lambda keeps `last_error`: a good night still names the error of a bad one."""
    bank(500, 200)
    invoices(("i-1", 1, 100))
    assert job()["last_error"] == 500
    assert job() == {"ok": 1, "skip": 0, "err": 0, "sum": 100.0, "last_error": 500}


def test_odd_a_customer_who_is_gone(job, invoices, bank, charged):
    """The error is swallowed and only counted. The others get their bill."""
    bank(200)
    invoices(("i-1", 1, 100, {"customer": "nobody"}), ("i-2", 1, 100))
    assert job() == {
        "ok": 1,
        "skip": 0,
        "err": 1,
        "sum": 100.0,
        "last_error": "'NoneType' object has no attribute 'get'",
    }
    assert charged() == [("i-2", 100.0)]
