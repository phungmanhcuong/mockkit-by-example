"""Reserving goods for a customer."""

import pytest
from mockkit.story import feature

QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/packing"
ENV = {"AWS_DEFAULT_REGION": "us-east-1", "STOCK_TABLE": "stock", "PACKING_QUEUE": QUEUE}
pytestmark = [feature("Reservations"), pytest.mark.mockkit(env=ENV, moto=["dynamodb", "sqs"])]


@pytest.fixture
def in_stock(story, mockkit):
    """STYLE 4, words for everybody: `in_stock(kettle=12)` says it and does it, so the two cannot differ."""

    def shelf(**goods):
        words = " and ".join(f"{qty} {sku}s" for sku, qty in goods.items())
        items = [{"sku": sku, "qty": qty} for sku, qty in goods.items()]
        story.given(f"{words} are in stock", run=lambda: mockkit.table("stock", *items, key="sku"))
        mockkit.queue("packing")

    return shelf


def left(mockkit):
    return {i["sku"]: i["qty"] for i in mockkit.items("stock")}


def test_a_customer_reserves_kettles(story, in_stock, buy, mockkit):
    """What a customer reserves is taken from the shelf and packed."""
    in_stock(kettle=12, mug=3)
    answer = story.when("a customer reserves 2 kettles", buy, "kettle", 2)
    with story.then("the customer hears that they are reserved"):
        assert (answer.value.status, answer.value.json()) == (202, {"status": "reserved"})
    with story.then("10 kettles and 3 mugs are left"):
        assert left(mockkit) == {"kettle": 10, "mug": 3}
    with story.then("the packing team is told to pack 2 kettles"):
        assert mockkit.messages("packing") == [{"sku": "kettle", "qty": 2}]


@pytest.mark.parametrize(
    ("wanted", "status", "rest"),
    [
        pytest.param(11, 202, 1, id="one less than there are"),
        pytest.param(12, 202, 0, id="all of them"),
        pytest.param(13, 409, 12, id="one too many"),
    ],
)
def test_nobody_gets_more_than_there_is(story, in_stock, buy, mockkit, wanted, status, rest):
    """A customer cannot reserve more than is in stock."""
    in_stock(kettle=12)
    answer = story.when(f"a customer reserves {wanted} kettles", buy, "kettle", wanted)
    with story.then(f"{rest} kettles are left"):
        assert left(mockkit) == {"kettle": rest}
    with story.then("only a reservation is packed"):
        assert (answer.value.status, len(mockkit.messages("packing"))) == (status, 1 if status == 202 else 0)


def test_nobody_can_pack(story, in_stock, buy, mockkit):
    """Goods that nobody will pack go back on the shelf."""
    in_stock(kettle=12)
    story.given("the packing team cannot be reached")
    mockkit.stub("sqs.SendMessage", error="QueueDoesNotExist")
    answer = story.when("a customer reserves 2 kettles", buy, "kettle", 2)
    with story.then("the customer is asked to try again"):
        assert answer.value.status == 503
    with story.then("all 12 kettles are still there"):
        assert left(mockkit) == {"kettle": 12}
