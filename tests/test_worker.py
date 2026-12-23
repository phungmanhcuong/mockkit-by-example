"""The worker, under the policy its role has in Terraform. Its mock files are in mocks/test_worker."""

import json

import pytest
import roles

from orders import worker

pytestmark = pytest.mark.mockkit(policy=roles.policy("worker"))


def deliver(mockkit, *order_ids):
    """Run the worker on one batch; the ids of the messages that go back to the queue."""
    records = [
        {"messageId": f"m-{i}", "eventSource": "aws:sqs", "body": json.dumps({"order_id": order_id})}
        for i, order_id in enumerate(order_ids, 1)
    ]
    answer = mockkit.invoke(worker.handler, {"Records": records})
    return [f["itemIdentifier"] for f in answer["batchItemFailures"]]


def test_an_order_is_shipped(mockkit):
    assert deliver(mockkit, "o-1") == []


def test_an_order_the_carrier_refuses_is_rejected(mockkit):
    assert deliver(mockkit, "o-1") == []


def test_orders_wait_while_the_carrier_has_a_problem(mockkit):
    """401, 429 and 503 are not the order's fault."""
    assert deliver(mockkit, "o-1", "o-2", "o-3") == ["m-1", "m-2", "m-3"]


@pytest.mark.mockkit(
    "mocks/one_new_order.json", env={"CARRIER_URL": "http://127.0.0.1:9"}, policy=roles.policy("worker")
)
def test_an_order_waits_while_the_carrier_cannot_be_reached(mockkit):
    assert deliver(mockkit, "o-1") == ["m-1"]


def test_a_finished_order_is_left_alone(mockkit):
    assert deliver(mockkit, "o-1", "o-2") == []


def test_one_bad_message_does_not_bring_the_others_back(mockkit):
    assert deliver(mockkit, "o-9", "o-1") == ["m-1"]


def test_a_slower_delivery_does_not_overwrite_the_faster_one(mockkit):
    """Both deliveries read NEW; the other one has finished the order meanwhile."""
    assert deliver(mockkit, "o-1") == []
