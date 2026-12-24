"""What the tests of this recipe share. Its code is in many files, and each can keep something in memory."""

import importlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

HERE = Path(__file__).parent
# each file after those it imports: a file that is loaded anew must find the new ones
FILES = [
    *("errors", "money", "pricing", "basket", "catalog", "customers", "shipping", "vouchers", "stock"),
    *("payment", "orders", "news", "undo", "web", "app", "cancel", "sweep"),
]


def load_anew():
    """A new Lambda environment: nothing is in memory. To load only app.py would not be enough, because other
    files remember something, too: the payment key, and that the carrier is down."""
    for name in FILES:
        importlib.reload(importlib.import_module(f"checkout.{name}"))


@pytest.fixture(autouse=True)
def app(mockkit):
    load_anew()
    return importlib.import_module("checkout.app")


@pytest.fixture(autouse=True)
def frozen(mockkit):
    """The clock of the test holds for all files. It stands still until a test moves it."""
    mockkit.clock.set(datetime(2026, 12, 24, 20, 0, tzinfo=UTC))
    with mockkit.clock.frozen():
        yield


@pytest.fixture
def says(mockkit):
    """`says("POST /pay/charges", status=402)`: what a company answers. The first that fits counts."""

    def stub(what, **answer):
        method, path = what.split()
        mockkit.load_doc({"http": [{"method": method, "path": path, **answer}]})

    return stub


@pytest.fixture
def run(mockkit):
    """`run(event, "cancel")` calls one of the three functions, each with its own role and its own memory.

    On AWS `cancel` does not find the payment key that `app` has in memory. If it did here, a role that may
    not read the key would go unnoticed.
    """
    last = ["app"]
    usual = iter(["mocks/usual.json"])

    def call(event, name="app", **more):
        for file in usual:  # at the first call: what the test has said comes before it
            mockkit.load(file)
        if name != last[0]:
            load_anew()
            last[0] = name
        policy = json.loads((HERE / f"roles/{name}.json").read_text(encoding="utf-8"))
        handler = importlib.import_module(f"checkout.{name}").handler
        return mockkit.invoke(
            handler, event, **{"function_name": name, "policy": policy, "timeout": 30, **more}
        )

    return call


@pytest.fixture
def order():
    """An order as the files hand it to each other. `order(voucher=None)` changes a part."""

    def make(**changes):
        lines = [{"sku": "kettle", "qty": 2, "cents": 4_200}, {"sku": "mug", "qty": 1, "cents": 700}]
        price = {"lines": [7_560, 630], "discount": 910, "shipping": 590, "tax": 1_402, "total": 8_780}
        base = {
            "pk": "o-1",
            "customer": "ann",
            "lines": lines,
            "price": price,
            "voucher": "TEN",
            "card": "tok-1",
        }
        return {**base, "asked": "...", **changes}

    return make


@pytest.fixture
def waits(monkeypatch):
    """How long the files would have slept."""
    seconds = []
    monkeypatch.setattr("time.sleep", seconds.append)
    return seconds
