"""One function behind four doors. The request looks different at each; one form of answer fits all."""

import base64

import pytest
from mockkit import sources

pytestmark = pytest.mark.mockkit("mocks/world.json")

BASKET = {"country": "DE", "lines": [{"sku": "kettle", "qty": 1}]}
DOORS = {
    "HTTP API": lambda **body: sources.http_api("POST", "/quotes", route="POST /quotes", **body),
    "REST API": lambda **body: sources.rest_api("POST", "/quotes", **body),
    "function URL": lambda **body: sources.function_url("POST", "/quotes", **body),
    "load balancer": lambda **body: sources.alb("POST", "/quotes", **body),
}
every_door = pytest.mark.parametrize("door", DOORS.values(), ids=list(DOORS))


@every_door
def test_a_quote(run, real, door):
    """`mockkit.invoke` refuses an answer that this door cannot read, and returns what the client gets."""
    real("discount", "tax:live")
    answer = run("quote", door(json=BASKET))
    assert (answer.status, answer.headers["content-type"]) == (200, "application/json")
    assert answer.json()["total_cents"] == 4_998


@every_door
def test_a_body_in_base64(run, real, door):
    """How bytes arrive, or any body when the API was told that its content type is binary."""
    event = door(json=BASKET)
    event["body"], event["isBase64Encoded"] = base64.b64encode(event["body"].encode()).decode(), True
    real("discount", "tax:live")
    assert run("quote", event).status == 200


@every_door
def test_a_refusal(run, door):
    answer = run("quote", door(body="no json"))
    assert answer.status == 400
    assert "send" in answer.json()["error"]


@every_door
def test_a_request_without_a_body(run, door):
    assert run("quote", door()).status == 400
