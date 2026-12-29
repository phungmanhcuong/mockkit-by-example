"""STYLE 3, the answers stand in Jsonnet: JSON with variables, functions and loops.

For many variants of one file. All tests but the last use `mocks/reserve.jsonnet`. What both files share
is in `mocks/shop.libsonnet`.
"""

import pytest


def shop(**values):
    """The same file, and what is different this time."""
    return pytest.mark.mockkit("mocks/reserve.jsonnet", values=values)


@shop()
def test_goods_are_reserved(buy):
    assert buy("kettle", 2).status == 202


@pytest.mark.parametrize(
    ("sku", "qty"),
    [
        pytest.param("mug", 1, marks=shop(sku="mug", qty=1), id="one mug"),
        pytest.param("kettle", 40, marks=shop(qty=40), id="a pallet of kettles"),
        pytest.param("tea pot, blue", 3, marks=shop(sku="tea pot, blue", qty=3), id="a name with a comma"),
    ],
)
def test_any_goods(buy, sku, qty):
    """The stubs know what each test buys, so a wrong number or name still fails."""
    assert buy(sku, qty).status == 202


@pytest.mark.parametrize(
    "status",
    [
        pytest.param(409, marks=shop(stock="ConditionalCheckFailedException"), id="sold out"),
        pytest.param(503, marks=shop(stock="ProvisionedThroughputExceededException"), id="table is busy"),
        pytest.param(503, marks=shop(stock="ResourceNotFoundException"), id="no such table"),
        pytest.param(503, marks=shop(stock="InternalServerError"), id="DynamoDB is down"),
        pytest.param(503, marks=shop(queue="QueueDoesNotExist"), id="no such queue: goods go back"),
        pytest.param(503, marks=shop(queue="OverLimit"), id="queue is full: goods go back"),
    ],
)
def test_everything_that_can_go_wrong(buy, status):
    """Six errors, one line each. In plain JSON these would be six files."""
    assert buy().status == status


@pytest.mark.mockkit("mocks/hundred.jsonnet")
def test_a_hundred_products_from_a_loop(buy, mockkit):
    assert (buy("p-7", 7).status, buy("p-7", 1).status) == (202, 409)
    left = {i["sku"]: i["qty"] for i in mockkit.items("stock")}
    assert (len(left), left["p-7"], left["p-8"]) == (100, 0, 8)
