"""Buying in the shop. The whole function with all its files, told in words that everybody understands."""

import pytest
from mockkit import sources
from mockkit.story import feature

pytestmark = [feature("Checkout"), pytest.mark.mockkit("mocks/shop.json")]
ANN = {"jwt": {"claims": {"sub": "ann"}, "scopes": None}}


@pytest.fixture
def in_stock(story, mockkit):
    """`in_stock(kettle=5, mug=20)` says it, and fails when `mocks/stock.json` holds something else."""

    def shelf(**goods):
        def look():
            assert {sku: n for sku, n in stock(mockkit).items() if sku in goods} == goods

        words = " and ".join(f"{n} {sku}s" for sku, n in goods.items())
        story.given(f"{words} are in stock", run=look)

    return shelf


def basket(kettles=2, total=8_780):
    """Kettles and a mug with the voucher TEN."""
    lines = [{"sku": "kettle", "qty": kettles}, {"sku": "mug", "qty": 1}]
    body = {"lines": lines, "country": "DE", "card": "tok-1", "voucher": "TEN", "total": total}
    headers = {"idempotency-key": "k-1"}
    return sources.http_api(
        "POST", "/checkouts", json=body, headers=headers, route="POST /checkouts", authorizer=ANN
    )


def stock(mockkit):
    return {i["pk"]: i["qty"] for i in mockkit.items("stock")}


def test_an_order_is_paid(story, in_stock, run, mockkit):
    """A customer pays, the goods are reserved, and the company hears of it."""
    in_stock(kettle=5, mug=20)
    story.given("Ann has the voucher TEN")

    answer = story.when("Ann buys 2 kettles and a mug for 87.80", run, basket())

    with story.then("the order is paid"):
        assert answer.value.status == 200
        assert answer.value.json()["state"] == "PAID"
    with story.then("3 kettles and 19 mugs are left"):
        assert stock(mockkit) == {"kettle": 3, "mug": 19, "teapot": 1}
    with story.then("the company hears of an order for 87.80"):
        assert [m["detail"]["total"] for m in mockkit.messages("heard")] == [8_780]


def test_a_declined_card_takes_nothing(story, in_stock, run, says, mockkit):
    """When the card is declined, everything that was taken is given back."""
    in_stock(kettle=5, mug=20)
    story.given("Ann's card has expired")
    says("POST /pay/charges", status=402, json={"reason": "expired"})

    answer = story.when("Ann buys 2 kettles and a mug for 87.80", run, basket())

    with story.then("she is told that the card has expired"):
        assert answer.value.status == 402
        assert answer.value.json()["reason"] == "expired"
    with story.then("all 5 kettles and 20 mugs are still there"):
        assert stock(mockkit) == {"kettle": 5, "mug": 20, "teapot": 1}
