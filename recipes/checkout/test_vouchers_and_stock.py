"""LEVEL 1, two files that take something and give it back. Both must be able to do each of it twice."""

import pytest

from checkout import stock, vouchers

VOUCHERS = pytest.mark.mockkit("mocks/vouchers.json")
STOCK = pytest.mark.mockkit("mocks/stock.json")


@pytest.fixture
def used_by(mockkit):
    return lambda code: next(v.get("used_by") for v in mockkit.items("vouchers") if v["pk"] == code)


@pytest.fixture
def left(mockkit):
    return lambda: {i["pk"]: i["qty"] for i in mockkit.items("stock")}


@VOUCHERS
def test_what_a_voucher_is_worth(used_by):
    assert vouchers.look("TEN", "o-1") == {"percent": 10}
    assert vouchers.look("FIVE", "o-1") == {"cents": 500, "min": 3_000}
    assert used_by("TEN") is None  # to look is not to take


@VOUCHERS
def test_a_bad_voucher_does_not_say_why():
    """Who tries codes must not learn which ones exist."""
    messages = set()
    for code in ("OLD", "USED", "NOPE"):
        with pytest.raises(vouchers.NotValid) as e:
            vouchers.look(code, "o-1")
        messages.add(str(e.value))
    assert len(messages) == 1


@VOUCHERS
def test_the_same_order_looks_again(order):
    """The customer has clicked twice, and the first click was faster."""
    vouchers.redeem(order())
    assert vouchers.look("TEN", "o-1") == {"percent": 10}
    with pytest.raises(vouchers.NotValid):
        vouchers.look("TEN", "o-2")


@pytest.mark.mockkit("mocks/vouchers.json", weather="stale_read")
def test_a_voucher_that_was_just_given_back(order):
    """`stale_read`: DynamoDB may answer as before the last write, if the code does not ask for more."""
    vouchers.redeem(order())
    vouchers.release(order())
    assert vouchers.look("TEN", "o-2") == {"percent": 10}


@VOUCHERS
def test_one_voucher_and_two_orders(order, used_by):
    vouchers.redeem(order())
    vouchers.redeem(order())  # the same order may ask again
    with pytest.raises(vouchers.NotValid, match="in the meantime"):
        vouchers.redeem(order(pk="o-2"))
    vouchers.release(order(pk="o-2"))  # not its own
    assert used_by("TEN") == "o-1"
    vouchers.release(order())
    vouchers.release(order())
    assert used_by("TEN") is None


@VOUCHERS
def test_a_voucher_that_was_deleted_does_not_come_back(order, mockkit):
    """An update makes a missing item: the voucher would be there again, without a value."""
    with pytest.raises(vouchers.NotValid):
        vouchers.redeem(order(voucher="GONE"))
    assert len(mockkit.items("vouchers")) == 4


@VOUCHERS
def test_an_order_without_a_voucher(order, mockkit):
    vouchers.redeem(order(voucher=None))
    vouchers.release(order(voucher=None))
    assert mockkit.calls == []


@STOCK
def test_take_and_put_back_each_of_it_twice(order, left):
    for _ in range(2):
        stock.reserve(order())
        assert left() == {"kettle": 3, "mug": 19, "teapot": 1}
    for _ in range(2):
        stock.release(order())
        assert left() == {"kettle": 5, "mug": 20, "teapot": 1}


@STOCK
def test_all_or_nothing(order, left):
    lines = [{"sku": "mug", "qty": 1}, {"sku": "kettle", "qty": 6}, {"sku": "sofa", "qty": 1}]
    with pytest.raises(stock.SoldOut) as e:
        stock.reserve(order(lines=lines))
    assert e.value.more == {"skus": ["kettle", "sofa"]}
    assert left() == {"kettle": 5, "mug": 20, "teapot": 1}


@STOCK
def test_nothing_was_taken_and_nothing_is_put_back(order, left):
    stock.release(order())
    assert left() == {"kettle": 5, "mug": 20, "teapot": 1}


@STOCK
def test_two_orders_want_the_last_teapot(order, mockkit, left):
    lines = [{"sku": "teapot", "qty": 1}]

    def take(n):
        try:
            return stock.reserve(order(pk=f"o-{n}", lines=lines))
        except stock.SoldOut as e:
            return e.more["skus"]

    results = mockkit.together(2, take)
    assert None in results
    assert ["teapot"] in results
    assert left()["teapot"] == 0


@pytest.mark.mockkit("mocks/stock.json", weather="calm")
def test_somebody_else_writes_at_this_moment(order, mockkit):
    """That is no "sold out". The customer may ask again."""
    reasons = [{"Code": "None"}, {"Code": "TransactionConflict"}, {"Code": "None"}]
    error = {
        "code": "TransactionCanceledException",
        "message": "...",
        "extra": {"CancellationReasons": reasons},
    }
    mockkit.load_doc({"aws": [{"service": "dynamodb", "operation": "TransactWriteItems", "error": error}]})
    with pytest.raises(stock.Unavailable):
        stock.reserve(order())
