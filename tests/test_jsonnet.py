"""Mock files in Jsonnet (JSON with variables, functions and loops), one feature in each test.

`recipes/reminders` shows it at work, with one file for many cases and a list in pages. For a short
file that one test uses, plain JSON is better.
"""

import pytest
from botocore.exceptions import ClientError

from quotes import discount

ENV = {"AWS_DEFAULT_REGION": "us-east-1", "PRICES_TABLE": "prices"}
KETTLE = {"lines": [{"sku": "kettle", "qty": 1}]}


@pytest.fixture(autouse=True)
def no_price_is_known():
    discount._prices.clear()


@pytest.mark.mockkit
def test_found_by_the_name_of_the_test():
    """`mocks/test_jsonnet/<test>.jsonnet`. A loop writes the prices of a to e."""
    lines = [{"sku": sku, "qty": 1} for sku in "abcde"]
    assert discount.handler({"lines": lines}, None) == {"net_cents": [100, 200, 300, 400, 500]}


@pytest.mark.mockkit("mocks/test_jsonnet/kettle.json")
def test_json_includes_jsonnet():
    """The file of the test stays JSON. What it shares with others may be Jsonnet."""
    assert discount.handler(KETTLE, None) == {"net_cents": [4200]}


@pytest.mark.mockkit("mocks/test_jsonnet/dearer.jsonnet", env=ENV)
def test_a_recorded_answer_with_one_change():
    """`--mockkit-record` writes JSON only. Jsonnet imports that file and changes the price."""
    assert discount.handler(KETTLE, None) == {"net_cents": [5000]}


@pytest.mark.parametrize("table", ["prices", "orders"])
@pytest.mark.mockkit("mocks/test_jsonnet/kettle.json")
def test_a_role_that_puts_its_arns_together(mockkit, table):
    role = {"file": "mocks/jsonnet/role.jsonnet", "values": {"reads": [table]}}
    if table == "prices":
        assert mockkit.invoke(discount.handler, KETTLE, policy=role) == {"net_cents": [4200]}
    else:
        with pytest.raises(ClientError, match="AccessDenied"):
            mockkit.invoke(discount.handler, KETTLE, policy=role)


@pytest.mark.mockkit(env=ENV)
def test_a_stub_of_a_story(story):
    story.given("a kettle costs 42.00", stub="mocks/test_jsonnet/dearer.jsonnet")
    asked = story.when("somebody wants one", discount.handler, KETTLE, None)
    with story.then("it costs 50.00 now"):
        assert asked.value == {"net_cents": [5000]}
