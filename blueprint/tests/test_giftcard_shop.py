"""shop.py alone, against mockkit's web server: every way the shop can answer, or not."""

import pytest
from giftcards.shop import NoAnswer, Shop


@pytest.fixture
def ask(mockkit):
    def due(**answer):
        mockkit.load_doc({"http": [{"path": "/orders/o-1", **answer}]})
        return Shop(mockkit.url + "/").due("o-1")

    return due


def test_an_order(ask):
    assert ask(json={"due_cents": 3000, "more": "ignored"}) == 3000


def test_no_such_order(ask):
    assert ask(status=404) is None


@pytest.mark.parametrize("answer", [{"status": 500}, {"status": 429}, {"fault": "connection_reset"}])
def test_the_shop_has_trouble(ask, answer):
    with pytest.raises(NoAnswer):
        ask(**answer)
