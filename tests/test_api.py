"""The API, under the policy its role has in Terraform. The mock files are in mocks/test_api, one per test."""

import json
import uuid

import pytest
import roles
from botocore.exceptions import ClientError
from mockkit import sources

from orders import api

pytestmark = pytest.mark.mockkit(policy=roles.policy("api"))


def post(mockkit, body, key="k-1"):
    headers = {"idempotency-key": key} if key else {}
    sent = {"body": body} if isinstance(body, str | bytes) else {"json": body}
    return mockkit.invoke(
        api.handler, sources.http_api("POST", "/orders", route="POST /orders", headers=headers, **sent)
    )


def read(mockkit, order_id):
    return mockkit.invoke(
        api.handler, sources.http_api("GET", f"/orders/{order_id}", route="GET /orders/{id}")
    )


def test_an_order_is_saved_and_queued(mockkit):
    answer = post(mockkit, {"sku": "kettle", "qty": 2})
    assert answer.status == 201
    assert answer.json() == {
        "id": str(uuid.uuid5(api.IDS, "k-1")),
        "sku": "kettle",
        "qty": 2,
        "status": "NEW",
    }


def test_an_order_without_a_key_gets_a_random_id(mockkit):
    first, second = (post(mockkit, {"sku": "kettle", "qty": 1}, key=None) for _ in range(2))
    assert (first.status, second.status) == (201, 201)
    assert first.json()["id"] != second.json()["id"]


def test_a_repeated_request_makes_one_order(mockkit):
    first, second = (post(mockkit, {"sku": "kettle", "qty": 2}) for _ in range(2))
    assert (first.status, second.status) == (201, 200)
    assert first.json() == second.json()


def test_a_key_used_for_another_order_is_a_conflict(mockkit):
    assert post(mockkit, {"sku": "kettle", "qty": 2}).status == 201
    assert post(mockkit, {"sku": "teapot", "qty": 2}).status == 409


def test_a_repeat_sends_the_message_the_first_try_could_not(mockkit):
    with pytest.raises(ClientError, match="AccessDenied"):
        post(mockkit, {"sku": "kettle", "qty": 2})
    assert post(mockkit, {"sku": "kettle", "qty": 2}).status == 200


def test_a_repeat_after_shipping_sends_nothing(mockkit):
    answer = post(mockkit, {"sku": "kettle", "qty": 2})
    assert (answer.status, answer.json()["label"]) == (200, "L-77")


@pytest.mark.parametrize(
    "body, says",
    [
        ("", "not JSON"),
        ("{", "not JSON"),
        (b"\xff\xfe", "not JSON"),
        ("[1]", "JSON object"),
        ({"qty": 1}, "sku"),
        ({"sku": "Kettle!", "qty": 1}, "sku"),
        ({"sku": "k" * 41, "qty": 1}, "sku"),
        ({"sku": "kettle"}, "qty"),
        ({"sku": "kettle", "qty": 0}, "qty"),
        ({"sku": "kettle", "qty": 101}, "qty"),
        ({"sku": "kettle", "qty": 1.5}, "qty"),
        ({"sku": "kettle", "qty": True}, "qty"),
    ],
)
def test_a_wrong_order_is_refused_before_any_aws_call(mockkit, body, says):
    answer = post(mockkit, body)
    assert answer.status == 400
    assert says in answer.json()["error"]


def test_a_body_in_base64_is_read(mockkit):
    assert post(mockkit, json.dumps({"sku": "kettle", "qty": 2}).encode()).status == 201


def test_an_order_can_be_read(mockkit):
    assert read(mockkit, "o-1").json() == {
        "id": "o-1",
        "sku": "kettle",
        "qty": 2,
        "status": "SHIPPED",
        "label": "L-77",
    }
    assert read(mockkit, "o-9").status == 404


def test_another_route_is_not_found(mockkit):
    assert (
        mockkit.invoke(api.handler, sources.http_api("DELETE", "/orders", route="DELETE /orders")).status
        == 404
    )
