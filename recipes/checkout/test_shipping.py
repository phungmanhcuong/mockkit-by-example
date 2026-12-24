"""LEVEL 1, a file alone: a web API, a table for bad days, and something that is kept in memory."""

import pytest

from checkout import shipping

pytestmark = pytest.mark.mockkit("mocks/shipping.json")
RATES = "GET /carrier/rates"


def test_the_carrier_knows(says):
    says(RATES, match={"query": {"country": "DE", "grams": "1500"}}, json={"cents": 640})
    assert shipping.cost("DE", 1_500) == 640


@pytest.mark.parametrize(
    "trouble",
    [
        {"status": 500},
        {"status": 429},
        {"fault": "connection_reset"},
        {"text": "<html>"},
        {"json": {}},
        {"json": []},
        {"json": {"cents": None}},
    ],
)
def test_our_own_table_when_the_carrier_has_a_problem(says, trouble):
    says(RATES, **trouble)
    assert shipping.cost("DE", 300) == 590


@pytest.mark.parametrize(
    ("grams", "cents"), [(1, 590), (1_000, 590), (1_001, 885), (2_000, 885), (2_001, 1_180)]
)
def test_our_own_table(says, grams, cents):
    says(RATES, status=500)
    assert shipping.cost("DE", grams) == cents


def test_a_slow_carrier_is_not_waited_for(says):
    says(RATES, json={"cents": 1}, delay=1.5)
    assert shipping.cost("DE", 300) == 590


def test_the_carrier_is_left_alone_for_half_a_minute(says, mockkit):
    """Each customer would wait a second for nothing."""
    says(RATES, status=500, times=1)
    says(RATES, json={"cents": 640})
    assert [shipping.cost("DE", 300) for _ in range(3)] == [590, 590, 590]
    mockkit.verify(RATES, times=1)
    mockkit.clock.advance(seconds=30)
    assert shipping.cost("DE", 300) == 640


def test_a_no_of_the_carrier_is_no_outage(says, mockkit):
    says(RATES, status=404)
    for _ in range(2):
        with pytest.raises(shipping.NotServed):
            shipping.cost("DE", 300)
    mockkit.verify(RATES, times=2)
