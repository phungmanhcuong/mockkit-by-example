"""The order of the work, with parts made of a few lines of Python. No mockkit: nothing here goes outside.

What is asked here: does a "no" stop the work, and does it try again when somebody was faster? How a card is
stored or what the shop answers is the business of other tests.
"""

from dataclasses import replace
from datetime import date

import pytest
from giftcards import work
from giftcards.cards import Changed
from giftcards.rules import Card, Refused

TODAY = date(2026, 12, 24)


class Cards:
    """A table in memory. `faster` are the balances somebody else writes just before us."""

    def __init__(self, *cards, faster=()):
        self.cards = {c.id: c for c in cards}
        self.faster = list(faster)

    def get(self, card_id):
        return self.cards.get(card_id)

    def save(self, before, after):
        if self.faster:
            self.cards[after.id] = replace(before, cents=self.faster.pop(0))
            raise Changed(after.id)
        self.cards[after.id] = after


class Shop:
    def __init__(self, **due):
        self.due = {"o-1": 3000, **due}.get


CARD = Card("c-1", 5000, date(2027, 6, 30))


def redeem(cards, card="c-1", order="o-1"):
    return work.redeem(card, order, cards=cards, shop=Shop(), today=TODAY)


def test_it_pays_and_writes_it_down():
    cards = Cards(CARD)
    assert redeem(cards) == 3000
    assert cards.get("c-1") == replace(CARD, cents=2000, used_for={"o-1": 3000})


@pytest.mark.parametrize(
    "card, order, why", [("c-9", "o-1", "no such card"), ("c-1", "o-9", "no such order")]
)
def test_a_no_stops_the_work(card, order, why):
    cards = Cards(CARD)
    with pytest.raises(Refused, match=why):
        redeem(cards, card, order)
    assert cards.get("c-1") == CARD


def test_somebody_was_faster():
    """The money that is left now counts, not what was there before."""
    cards = Cards(CARD, faster=[1000])
    assert redeem(cards) == 1000
    assert cards.get("c-1").cents == 0


def test_somebody_is_always_faster():
    with pytest.raises(Changed):
        redeem(Cards(CARD, faster=[4000, 3000, 2000]))


def test_the_same_order_again_writes_nothing():
    cards = Cards(replace(CARD, used_for={"o-1": 700}), faster=[1])
    assert redeem(cards) == 700
    assert cards.faster == [1]
