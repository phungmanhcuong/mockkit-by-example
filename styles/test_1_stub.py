"""STYLE 1, the answers stand in the test. For a function that asks AWS once or twice."""

import pytest

QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/packing"
ENV = {"AWS_DEFAULT_REGION": "us-east-1", "STOCK_TABLE": "stock", "PACKING_QUEUE": QUEUE}
pytestmark = pytest.mark.mockkit(env=ENV)


def test_goods_are_reserved(buy, mockkit):
    mockkit.stub("dynamodb.UpdateItem", {"Key": {"sku": "kettle"}, "ExpressionAttributeValues": {":by": -2}})
    message = {"$json": {"sku": "kettle", "qty": 2}}
    mockkit.stub("sqs.SendMessage", {"QueueUrl": QUEUE, "MessageBody": message}, {"MessageId": "m-1"})
    assert buy("kettle", 2).status == 202


def test_not_enough_in_stock(buy, mockkit):
    """Nobody is told: a message would have no stub, and the test would fail."""
    mockkit.stub("dynamodb.UpdateItem", error="ConditionalCheckFailedException")
    assert buy("kettle", 50).status == 409


def test_the_queue_is_down_and_the_goods_go_back(buy, mockkit):
    mockkit.stub("dynamodb.UpdateItem")
    mockkit.stub("sqs.SendMessage", error="QueueDoesNotExist")
    assert buy("kettle", 2).status == 503
    took, put_back = mockkit.verify(
        "dynamodb.UpdateItem", times=2, match={"Key": {"sku": "kettle"}}, plain=True
    )
    assert [c.request["ExpressionAttributeValues"][":by"] for c in (took, put_back)] == [
        {"N": "-2"},
        {"N": "2"},
    ]
