"""LEVEL 1, a file alone: the states of an order, and two functions that want to change it at the same
moment."""

import pytest

from checkout import orders

pytestmark = pytest.mark.mockkit("mocks/orders.json")


def test_what_goes_in_comes_out(order):
    """Also the numbers: DynamoDB gives them back as Decimal, and those cannot become JSON."""
    new = orders.open_(order())
    assert orders.find("o-1") == new == {**order(), "state": "OPEN", "opened": 1_798_142_400}
    assert type(orders.find("o-1")["price"]["lines"][0]) is int


def test_the_first_one_counts(order):
    orders.open_(order())
    assert orders.open_(order(card="another"))["card"] == "tok-1"


@pytest.mark.parametrize(("old", "new", "now"), [("OPEN", "PAID", "PAID"), ("PAID", "CANCELLED", "OPEN")])
def test_a_move_starts_at_the_right_state(order, old, new, now):
    opened = orders.open_(order())
    assert orders.move(opened, old, new)["state"] == now
    assert orders.find("o-1")["state"] == now


def test_paid_or_failed_but_not_both(order, mockkit):
    """`sweep` gives the order up while `app` finishes it. Both are told what became of it."""
    opened = orders.open_(order())
    mockkit.meet("dynamodb.UpdateItem", 2)
    states = mockkit.together(2, lambda n: orders.move(opened, "OPEN", ("PAID", "FAILED")[n])["state"])
    assert states in (["PAID", "PAID"], ["FAILED", "FAILED"])


def test_the_id_depends_on_customer_and_key():
    who = [("ann", "1"), ("bob", "1"), ("ann", "2"), ("an", "n1")]
    assert len({orders.id_for(*w) for w in who}) == 4
    assert [orders.id_for(*w) for w in who] == [orders.id_for(*w) for w in who]


@pytest.mark.mockkit(weather="calm")
def test_orders_that_were_left_open(order, mockkit):
    for n in range(3):
        orders.open_(order(pk=f"o-{n}"))
        mockkit.clock.advance(minutes=10)
    orders.move(order(pk="o-0"), "OPEN", "PAID")
    assert [o["pk"] for o in orders.forgotten(900)] == ["o-1"]  # o-2 is ten minutes old


def test_an_order_that_must_be_there():
    with pytest.raises(KeyError):
        orders.must_find("o-404")
