"""LEVEL 1, a file alone with its own mock file: only its table exists.

If it used another one, the test would fail.
"""

import pytest

from checkout import catalog, customers


@pytest.mark.mockkit("mocks/catalog.json")
def test_prices_and_weights():
    assert catalog.look_up(["mug", "kettle"]) == {
        "mug": {"cents": 700, "grams": 300},
        "kettle": {"cents": 4_200, "grams": 1_200},
    }


@pytest.mark.mockkit("mocks/catalog.json")
def test_all_that_is_missing_is_named():
    with pytest.raises(catalog.Unknown) as e:
        catalog.look_up(["sofa", "mug", "bed"])
    assert e.value.more == {"skus": ["sofa", "bed"]}


LEFT = {"UnprocessedKeys": {"products": {"Keys": [{"pk": "mug"}]}}}


@pytest.mark.mockkit("mocks/catalog.json", weather="calm")
def test_dynamodb_leaves_one_out(mockkit, waits):
    """It is there, DynamoDB just had no time for it. Without a look at `UnprocessedKeys` it would be
    "unknown"."""
    kettle = {"Responses": {"products": [{"pk": "kettle", "cents": 4_200, "grams": 1_200}]}}
    stub = {"service": "dynamodb", "operation": "BatchGetItem", "plain": True, "times": 1}
    mockkit.load_doc({"aws": [{**stub, "response": {**kettle, **LEFT}}]})
    assert set(catalog.look_up(["kettle", "mug"])) == {"kettle", "mug"}
    first, second = mockkit.verify("dynamodb.BatchGetItem", times=2)
    assert second.request["RequestItems"]["products"]["Keys"] == [{"pk": {"S": "mug"}}]


@pytest.mark.mockkit("mocks/catalog.json", weather="calm")
def test_dynamodb_never_has_time(mockkit, waits):
    stub = {
        "service": "dynamodb",
        "operation": "BatchGetItem",
        "plain": True,
        "response": {"Responses": {}, **LEFT},
    }
    mockkit.load_doc({"aws": [stub]})
    with pytest.raises(catalog.Unavailable):
        catalog.look_up(["mug"])
    assert len(waits) == 3


@pytest.mark.mockkit("mocks/customers.json")
@pytest.mark.parametrize(("customer", "group"), [("sam", "staff"), ("ann", "normal")])
def test_who_is_special(customer, group):
    assert customers.group(customer) == group
