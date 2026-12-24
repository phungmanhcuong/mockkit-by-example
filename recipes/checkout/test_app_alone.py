"""LEVEL 2, the handler alone: its neighbours are replaced, so only the order of the work is tested.

The replacements know the real functions (`create_autospec`): a call with a missing or an extra argument
fails, as it would in the real file. Without that, a test like this stays green when somebody changes a
neighbour.
"""

import json
from unittest.mock import Mock, call, create_autospec

import pytest
from mockkit import sources

from checkout import errors, payment

NEIGHBOURS = ["catalog", "customers", "news", "orders", "payment", "shipping", "stock", "undo", "vouchers"]
BASKET = {"lines": [{"sku": "kettle", "qty": 2}], "country": "DE", "card": "tok-1", "total": 8_990}
EVENT = sources.http_api(
    "POST",
    "/checkouts",
    json=BASKET,
    headers={"idempotency-key": "k-1"},
    route="POST /checkouts",
    authorizer={"jwt": {"claims": {"sub": "ann"}, "scopes": None}},
)


@pytest.fixture
def shop(app, monkeypatch):
    """All neighbours, on a day when everything goes well. `shop.mock_calls` has all calls in their order."""
    all_of_them = Mock()
    for name in NEIGHBOURS:
        fake = create_autospec(getattr(app, name), spec_set=True)
        all_of_them.attach_mock(fake, name)
        monkeypatch.setattr(app, name, fake)
    all_of_them.orders.id_for.return_value = "o-1"
    all_of_them.orders.find.return_value = None
    all_of_them.orders.open_.side_effect = lambda order: {**order, "state": "OPEN"}
    all_of_them.orders.move.side_effect = lambda order, old, new, **more: {**order, "state": new, **more}
    all_of_them.catalog.look_up.return_value = {"kettle": {"cents": 4_200, "grams": 1_200}}
    all_of_them.customers.group.return_value = "normal"
    all_of_them.shipping.cost.return_value = 590
    return all_of_them


@pytest.fixture
def send(app, mockkit):
    return lambda event=EVENT: mockkit.invoke(app.handler, event)


def names(shop):
    return [c[0] for c in shop.mock_calls]


def test_the_order_of_the_work(shop, send, mockkit):
    """Ask, write down, take, charge, tell."""
    assert send().json()["state"] == "PAID"
    assert names(shop) == [
        "orders.id_for",
        "orders.find",
        "catalog.look_up",
        "customers.group",
        "shipping.cost",
        "orders.open_",
        "vouchers.redeem",
        "stock.reserve",
        "payment.charge",
        "orders.move",
        "news.tell",
    ]
    assert mockkit.calls == []  # really alone


def test_what_the_neighbours_are_given(shop, send):
    """2 kettles of 1200 g are 2400 g for the carrier."""
    send()
    assert shop.mock_calls[2:5] == [
        call.catalog.look_up(["kettle"]),
        call.customers.group("ann"),
        call.shipping.cost("DE", 2_400),
    ]


def test_the_price_the_customer_saw_is_an_old_one(shop, send):
    shop.catalog.look_up.return_value = {"kettle": {"cents": 4_300, "grams": 1_200}}
    answer = send()
    assert (answer.status, answer.json()) == (409, {"error": "the price has changed", "total": 9_190})
    shop.orders.open_.assert_not_called()


@pytest.mark.parametrize(
    ("place", "later"),
    [
        ("vouchers.redeem", ["stock.reserve", "payment.charge"]),
        ("stock.reserve", ["payment.charge"]),
        ("payment.charge", []),
    ],
)
def test_a_neighbour_says_no(shop, send, place, later):
    """The failure is written down before anything is undone: if the function dies here, the next try
    knows."""
    file, function = place.split(".")
    getattr(getattr(shop, file), function).side_effect = errors.Problem("no, thank you", skus=["kettle"])
    answer = send()
    assert (answer.status, answer.json()) == (409, {"error": "no, thank you", "skus": ["kettle"]})
    assert names(shop)[-2:] == ["orders.move", "undo.everything"]
    assert not set(later) & set(names(shop))


@pytest.mark.parametrize("place", ["vouchers.redeem", "stock.reserve", "payment.charge"])
def test_a_neighbour_is_out_of_reach(shop, send, place):
    """Nothing is undone and nothing is written: the same request goes on later."""
    file, function = place.split(".")
    getattr(getattr(shop, file), function).side_effect = errors.Unavailable("later")
    answer = send()
    assert (answer.status, answer.headers["retry-after"]) == (503, "5")
    assert names(shop)[-1] == place


def stored(app, state, **more):
    """An order of the same basket, from an earlier request."""
    asked = str(app.basket.parse(json.dumps(BASKET)))
    return {"pk": "o-1", "customer": "ann", "asked": asked, "state": state, "price": {"total": 8_990}, **more}


def test_an_order_that_is_paid_already(app, shop, send):
    shop.orders.find.return_value = stored(app, "PAID")
    assert send().json() == {"id": "o-1", "state": "PAID", "total": 8_990}
    assert names(shop) == ["orders.id_for", "orders.find"]


def test_an_order_that_was_left_open(app, shop, send):
    """It is not priced again: the customer has agreed to the first price."""
    shop.orders.find.return_value = stored(app, "OPEN")
    assert send().status == 200
    assert names(shop)[2] == "vouchers.redeem"


def test_an_order_that_failed_before(app, shop, send):
    """The same answer again, and it is undone once more: the first try may have died in the middle of
    that."""
    shop.orders.find.return_value = stored(
        app, "FAILED", why="sold out", status=409, more={"skus": ["kettle"]}
    )
    assert send().json() == {"error": "sold out", "skus": ["kettle"]}
    assert names(shop) == ["orders.id_for", "orders.find", "undo.everything"]


def test_the_key_of_another_basket(app, shop, send):
    shop.orders.find.return_value = {**stored(app, "PAID"), "asked": "something else"}
    assert send().status == 422


def test_somebody_else_gave_the_order_up_meanwhile(app, shop, send):
    """`sweep` was faster. The card was charged a moment later, so it must be undone here."""
    failed = {"state": "FAILED", "why": "not finished in time", "status": 409, "more": {}}
    shop.orders.move.side_effect = lambda order, old, new, **more: {**order, **failed}
    assert send().status == 409
    shop.news.tell.assert_not_called()
    assert names(shop)[-1] == "undo.everything"


def test_a_replacement_refuses_what_the_real_file_would_refuse(shop):
    """Why `create_autospec`: a plain Mock takes everything."""
    with pytest.raises(TypeError):
        shop.payment.charge()
    with pytest.raises(AttributeError):
        shop.payment.charge_card({})
    assert callable(payment.charge)


def test_a_request_without_a_key(shop, send):
    assert send({**EVENT, "headers": {}}).status == 400
    assert shop.mock_calls == []
