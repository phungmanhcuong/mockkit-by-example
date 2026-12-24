"""LEVEL 1, a file alone: the easiest one.

No AWS, no mock file. The prices are tested in pricing.cases.json.
"""

import pytest

from checkout import money


@pytest.mark.parametrize(
    ("cents", "rate", "result"), [(100, 10, 10), (5, 10, 1), (4, 10, 0), (29, 100, 29), (0, 50, 0)]
)
def test_percent(cents, rate, result):
    assert money.percent(cents, rate) == result


@pytest.mark.parametrize(
    ("cents", "rate", "tax"), [(11_900, 19, 1_900), (10_900, 9, 900), (1, 19, 0), (500, 0, 0)]
)
def test_the_tax_inside_a_price(cents, rate, tax):
    assert money.included_tax(cents, rate) == tax


def test_no_cent_gets_lost():
    """For every amount: the parts make the whole, and none is more than one cent from its fair share."""
    for cents in range(0, 500, 7):
        for over in ([1, 1, 1], [4_200, 700], [0, 5, 0], [99, 1, 1, 1]):
            parts = money.spread(cents, over)
            assert sum(parts) == cents
            assert all(abs(p - cents * o / sum(over)) < 1 for p, o in zip(parts, over, strict=True))


def test_nothing_to_split_over():
    assert money.spread(100, [0, 0]) == [0, 0]
