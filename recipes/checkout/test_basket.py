"""LEVEL 1, a file alone: what a stranger may send. Because of this file no other one has to check it."""

import json

import pytest

from checkout import basket

GOOD = {"lines": [{"sku": "kettle", "qty": 1}], "country": "DE", "card": "tok-1", "total": 4_790}


def test_a_basket():
    sent = {
        **GOOD,
        "lines": [{"sku": " Mug ", "qty": 1}, {"sku": "kettle", "qty": 1}, {"sku": "mug", "qty": 2}],
    }
    found = basket.parse(json.dumps({**sent, "country": "de", "voucher": "ten"}))
    assert found.lines == (("kettle", 1), ("mug", 3))  # sorted, and the same thing is one line
    assert (found.country, found.voucher) == ("DE", "TEN")


def test_the_same_wish_written_differently_is_the_same_basket():
    """app.py compares baskets to see whether a key is used twice."""
    one = {**GOOD, "lines": [{"sku": "a", "qty": 1}, {"sku": "b", "qty": 2}]}
    two = {**GOOD, "lines": [{"sku": "B", "qty": 2}, {"sku": "a", "qty": 1}], "voucher": ""}
    assert basket.parse(json.dumps(one)) == basket.parse(json.dumps(two))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"lines": []}, "at least one"),
        ({"lines": "kettle"}, "at least one"),
        ({"lines": ["kettle"]}, "sku and qty"),
        ({"lines": [{"sku": "", "qty": 1}]}, "sku"),
        ({"lines": [{"sku": 5, "qty": 1}]}, "sku"),
        ({"lines": [{"sku": "mug", "qty": 0}]}, "qty"),
        ({"lines": [{"sku": "mug", "qty": True}]}, "qty"),
        ({"lines": [{"sku": "mug", "qty": 1.5}]}, "qty"),
        ({"lines": [{"sku": "mug", "qty": 60}, {"sku": "MUG", "qty": 60}]}, "99 of each"),
        ({"lines": [{"sku": f"s-{n}", "qty": 1} for n in range(21)]}, "at most 20"),
        ({"country": "FR"}, "do not sell to FR"),
        ({"country": None}, "country"),
        ({"card": ""}, "card"),
        ({"voucher": 5}, "voucher"),
        ({"total": -1}, "total"),
        ({"total": "4790"}, "total"),
    ],
)
def test_not_a_basket(change, message):
    with pytest.raises(basket.Invalid, match=message):
        basket.parse(json.dumps({**GOOD, **change}))


@pytest.mark.parametrize("body", [None, "", "kettle", "[]", "5"])
def test_not_even_json(body):
    with pytest.raises(basket.Invalid):
        basket.parse(body)
