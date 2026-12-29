"""What boto3 does when AWS says "not now": the stubs' errors go through its real retry code."""

import pytest
import roles
from botocore.exceptions import ClientError
from mockkit import sources

from orders import api, store


@pytest.mark.mockkit("mocks/retries/throttled_twice.json", policy=roles.policy("api"))
def test_two_throttled_writes_are_no_error(mockkit):
    """Three tries of one PutItem, and no real waiting."""
    assert store.create(store.Order("o-1", "kettle", 2))
    tries = mockkit.verify("dynamodb.PutItem", times=3)
    assert [t.attempt for t in tries] == [1, 2, 3]
    assert tries[-1].waited > 0  # the seconds boto3 would have slept


@pytest.mark.mockkit(env={"ORDERS_TABLE": "orders"})
def test_a_write_that_is_always_throttled_fails_loudly(mockkit):
    mockkit.stub("dynamodb.PutItem", error="ProvisionedThroughputExceededException")
    with pytest.raises(ClientError, match="ProvisionedThroughputExceededException"):
        store.create(store.Order("o-1", "kettle", 2))


@pytest.mark.mockkit(
    "mocks/test_api/test_a_repeat_after_shipping_sends_nothing.json",
    policy=roles.policy("api"),
    deny=[{"action": "dynamodb:GetItem"}],
)
def test_a_missing_permission_is_not_taken_for_a_missing_order(mockkit):
    """`deny` takes one permission away; the API must not answer 404 or 409 then."""
    request = sources.http_api("GET", "/orders/o-1", route="GET /orders/{id}")
    with pytest.raises(ClientError, match="not authorized to perform: dynamodb:GetItem"):
        mockkit.invoke(api.handler, request)
