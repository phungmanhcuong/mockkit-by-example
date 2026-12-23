"""C alone: records of the table's stream, built with `sources.dynamodb_stream`."""

import json

import pytest
import roles
from mockkit import sources
from mockkit.sources import Change

from orders import announce

pytestmark = pytest.mark.mockkit(policy=roles.policy("announce"), env={"BUS_NAME": "orders"})
NEW = {"pk": "o-1", "sku": "kettle", "qty": 2, "status": "NEW"}


def finished(order_id):
    old = {**NEW, "pk": order_id}
    return Change(old, {**old, "status": "SHIPPED", "label": f"L-{order_id}"})


def announced(mockkit, *changes):
    event = sources.dynamodb_stream("orders", *changes)
    numbers = [r["dynamodb"]["SequenceNumber"] for r in event["Records"]]
    answer = mockkit.invoke(announce.handler, event)
    return [numbers.index(f["itemIdentifier"]) for f in answer["batchItemFailures"]]


@pytest.mark.parametrize(
    "change",
    [
        Change(new=NEW),
        Change(old=NEW),
        Change({**NEW, "status": "SHIPPED"}, {**NEW, "status": "SHIPPED", "mailed": True}),
        Change(NEW, {**NEW, "note": "gift"}),
    ],
    ids=["created", "deleted", "mailed", "still-new"],
)
def test_other_changes_are_no_news(mockkit, change):
    """No stub: a call to EventBridge would fail the test."""
    assert announced(mockkit, change) == []


@pytest.mark.mockkit(weather="calm")  # it counts calls, and bad weather repeats some
def test_ten_changes_are_one_call(mockkit):
    """`answer` replaces a stub by a function, here one that takes any number of entries."""
    mockkit.answer("events.PutEvents", lambda r: {"Entries": [{"EventId": "e"} for _ in r["Entries"]]})
    assert announced(mockkit, *(finished(f"o-{n}") for n in range(10))) == []
    (call,) = mockkit.verify("events.PutEvents")
    details = [json.loads(e["Detail"]) for e in call.request["Entries"]]
    assert [d["label"] for d in details] == [f"L-o-{n}" for n in range(10)]


@pytest.mark.mockkit(weather="calm")  # it counts calls, and bad weather repeats some
def test_the_stream_starts_again_at_the_first_news_the_bus_did_not_take(mockkit):
    """PutEvents can fail for one entry and still answer 200; the mock file has such an answer."""
    assert announced(mockkit, finished("o-1"), finished("o-2"), finished("o-3")) == [1]
