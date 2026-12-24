"""LEVEL 1: two files that must not stop when something fails."""

import json

import pytest

from checkout import news, payment, stock, undo, vouchers


@pytest.mark.mockkit("mocks/news.json")
def test_what_the_others_hear(order, mockkit):
    assert news.tell("OrderPaid", order()) is True
    (event,) = mockkit.messages("heard")
    assert event["detail-type"] == "OrderPaid"
    assert event["detail"] == {"order": "o-1", "customer": "ann", "total": 8_780}  # nobody gets the card


FULL = {"FailedEntryCount": 1, "Entries": [{"ErrorCode": "InternalFailure", "ErrorMessage": "no"}]}


@pytest.mark.mockkit("mocks/news.json", weather="calm")
@pytest.mark.parametrize(
    "answer", [{"response": FULL}, {"error": {"code": "InternalException", "message": "no"}}]
)
def test_nobody_hears_it(order, mockkit, capsys, answer):
    """The first answer is a 200, with the failure inside. The order stands, and the log tells."""
    mockkit.load_doc({"aws": [{"service": "events", "operation": "PutEvents", **answer}]})
    assert news.tell("OrderPaid", order()) is False
    assert json.loads(capsys.readouterr().out)["not told"] == "OrderPaid"


STEPS = {"payment": (payment, "refund"), "stock": (stock, "release"), "voucher": (vouchers, "release")}


@pytest.mark.parametrize("broken", [[], ["payment"], ["stock", "voucher"], ["payment", "stock", "voucher"]])
def test_every_part_gets_its_turn(order, monkeypatch, broken):
    """No AWS here: the three files have their own tests. What counts is that one failure does not stop the
    others."""
    done = []

    def step(name):
        def one(order):
            done.append(name)
            if name in broken:
                raise RuntimeError("no")

        return one

    for name, (file, function) in STEPS.items():
        monkeypatch.setattr(file, function, step(name))
    assert undo.everything(order()) == broken
    assert done == ["payment", "stock", "voucher"]  # the customer's money first
