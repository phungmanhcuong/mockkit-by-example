"""LEVEL 3, everything together: the real files, their tables, and the two companies.

The files have their own tests, so there are few here for each of them. What can only be seen here: that
they fit, and that the work can stop between any two of them.
"""

import importlib
from contextlib import suppress

import pytest
from mockkit import sources

pytestmark = pytest.mark.mockkit("mocks/shop.json")

ANN = {"jwt": {"claims": {"sub": "ann"}, "scopes": None}}
BEFORE = {"stock": {"kettle": 5, "mug": 20, "teapot": 1}, "voucher": None, "notes": 0}
AFTER = {"stock": {"kettle": 3, "mug": 19, "teapot": 1}, "voucher": True, "notes": 1}


@pytest.fixture
def buy(run):
    """Two kettles and a mug with the voucher TEN: 87.80 in all."""

    def send(key="k-1", customer=ANN, **changes):
        lines = [{"sku": "kettle", "qty": 2}, {"sku": "mug", "qty": 1}]
        body = {"lines": lines, "country": "DE", "card": "tok-1", "voucher": "TEN", "total": 8_780, **changes}
        headers = {"idempotency-key": key}
        route = {"route": "POST /checkouts", "authorizer": customer}
        return run(sources.http_api("POST", "/checkouts", json=body, headers=headers, **route))

    return send


@pytest.fixture
def world(mockkit):
    """What the tables say about stock and voucher."""

    def look():
        ten = next(v for v in mockkit.items("vouchers") if v["pk"] == "TEN")
        return {
            "stock": {i["pk"]: i["qty"] for i in mockkit.items("stock")},
            "voucher": True if "used_by" in ten else None,
            "notes": len(mockkit.items("reservations")),
        }

    return look


@pytest.fixture
def states(mockkit):
    return lambda: [o["state"] for o in mockkit.items("orders")]


@pytest.fixture
def keys(mockkit):
    """How often each company did something: once for each key, however often it was asked."""

    def look(path):
        return len({c["headers"]["idempotency-key"] for c in mockkit.http.calls if c["path"] == path})

    return look


def test_an_order(buy, world, states, mockkit):
    answer = buy().json()
    assert (answer["state"], answer["total"], answer["lines"]) == ("PAID", 8_780, [7_560, 630])
    assert (world(), states()) == (AFTER, ["PAID"])
    assert [m["detail"]["total"] for m in mockkit.messages("heard")] == [8_780]


def test_the_parts_agree_on_the_weight(buy, mockkit):
    """`catalog` has grams, the carrier wants grams, and app.py multiplies. A unit test of each would not
    notice."""
    buy()
    (asked,) = mockkit.verify("GET /carrier/rates")
    assert asked.request["query"] == {"country": "DE", "grams": "2700"}


@pytest.mark.parametrize(
    ("changes", "status", "error"),
    [
        ({"lines": [{"sku": "sofa", "qty": 1}]}, 404, "no such product"),
        ({"voucher": "OLD"}, 409, "this voucher is not valid"),
        ({"total": 9_000}, 409, "the price has changed"),
        ({"country": "FR"}, 400, "we do not sell to FR"),
    ],
)
def test_a_no_before_the_order_leaves_no_trace(buy, world, states, changes, status, error):
    answer = buy(**changes)
    assert (answer.status, answer.json()["error"]) == (status, error)
    assert (world(), states()) == (BEFORE, [])


def test_sold_out(buy, world, states, keys):
    """The voucher was taken first, so it must be given back."""
    lines = [{"sku": "kettle", "qty": 6}]
    answer = buy(lines=lines, total=22_680)
    assert (answer.status, answer.json()) == (409, {"error": "not enough in stock", "skus": ["kettle"]})
    assert (world(), states(), keys("/pay/charges")) == (BEFORE, ["FAILED"], 0)


def test_the_card_is_declined(buy, says, world, states):
    says("POST /pay/charges", status=402, json={"reason": "expired"})
    for _ in range(2):  # the same key gets the same answer
        answer = buy()
        assert (answer.status, answer.json()["reason"]) == (402, "expired")
    assert (world(), states()) == (BEFORE, ["FAILED"])


def test_another_card_after_that(buy, says, world, states):
    says("POST /pay/charges", match={"json": {"card": "bad"}}, status=402, json={"reason": "expired"})
    assert buy(card="bad").status == 402
    assert buy(card="tok-1").status == 422  # the old key belongs to the old order
    assert buy(key="k-2", card="tok-1").status == 200
    assert (world(), sorted(states())) == (AFTER, ["FAILED", "PAID"])


# --- it stops between two files

STOPS = ["vouchers.redeem", "stock.reserve", "payment.charge", "orders.open_", "orders.move", "news.tell"]


@pytest.fixture
def dies(monkeypatch):
    """`dies("stock.reserve", "after")`: the function dies before or after this call, once."""

    def at(place, when):
        name, function = place.split(".")
        file = importlib.import_module(f"checkout.{name}")
        real = getattr(file, function)

        def once(*args, **more):
            monkeypatch.setattr(file, function, real)
            if when == "after":
                real(*args, **more)
            raise MemoryError(place)

        monkeypatch.setattr(file, function, once)

    return at


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("place", STOPS)
def test_it_dies_and_the_customer_sends_again(buy, dies, world, states, keys, place, when):
    """Wherever it stopped: one order, one charge, and everything taken once."""
    dies(place, when)
    with pytest.raises(MemoryError):
        buy()
    assert buy().json()["state"] == "PAID"
    assert (world(), states()) == (AFTER, ["PAID"])
    assert (keys("/pay/charges"), keys("/pay/refunds")) == (1, 0)


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("place", ["orders.move", "payment.refund", "stock.release", "vouchers.release"])
def test_it_dies_while_it_undoes(buy, says, dies, world, states, place, when):
    """The state FAILED was written first, so the next request undoes the rest."""
    says("POST /pay/charges", status=402, json={"reason": "expired"})
    dies(place, when)
    with suppress(MemoryError):
        buy()
    assert buy().status == 402
    assert (world(), states()) == (BEFORE, ["FAILED"])


def test_the_answer_of_the_payment_company_is_lost(buy, says, world, keys):
    """Nobody knows whether the card was charged. Nothing is undone, and the next try has the same key."""
    says("POST /pay/charges", fault="empty_response", times=1)
    assert buy().status == 503
    assert world() == AFTER  # kept for the customer
    assert buy().status == 200
    assert keys("/pay/charges") == 1


def test_the_carrier_is_down(buy, says):
    """Our own table says 11.80 for 2.7 kg. The customer saw 5.90 and is asked again, instead of paying
    more."""
    says("GET /carrier/rates", status=500)
    answer = buy()
    assert (answer.status, answer.json()["total"]) == (409, 8_190 + 1_180)
    assert buy(total=8_190 + 1_180).status == 200


def test_the_customer_clicks_twice(buy, mockkit, world, states, keys):
    """Both requests do the same work side by side. Neither may be told "no" because of the other."""
    answers = mockkit.together(2, lambda n: buy())
    assert {a.status for a in answers} <= {200, 503}
    assert buy().status == 200
    assert (world(), states(), keys("/pay/charges")) == (AFTER, ["PAID"], 1)


def test_one_voucher_and_two_customers(buy, mockkit, world, states):
    bob = {"jwt": {"claims": {"sub": "bob"}, "scopes": None}}
    mockkit.meet("dynamodb.PutItem", 2)  # both have looked at the voucher, and it was free
    answers = mockkit.together(2, lambda n: buy(customer=(ANN, bob)[n]).status)
    assert sorted(answers) == [200, 409]
    assert (world(), sorted(states())) == (AFTER, ["FAILED", "PAID"])


@pytest.mark.mockkit(weather="rough")
def test_on_a_bad_day(buy, world, states):
    assert buy().status == 200
    assert (world(), states()) == (AFTER, ["PAID"])


def test_the_role_fits(buy, says, to_spare):
    """The union of what all files need. A new call in any of them shows up here."""
    says("POST /pay/charges", status=402, json={}, times=1)
    buy()
    buy(key="k-2")
    assert to_spare() == []


FILE_NEEDS = [
    ("dynamodb:BatchGetItem", "products"),
    ("dynamodb:PutItem", "reservations"),
    ("dynamodb:UpdateItem", "vouchers"),
    ("ssm:GetParameter", ""),
]


@pytest.mark.parametrize(("action", "table"), FILE_NEEDS)
def test_a_permission_of_one_file_is_missing(buy, mockkit, action, table):
    """The customer gets a 503 and no ARN. Nothing is undone: when the role is put right, the order goes
    on."""
    mockkit.deny(action, f"arn:aws:dynamodb:*:*:table/{table}" if table else "*")
    answer = buy()
    assert (answer.status, answer.json()) == (503, {"error": "please try again"})
