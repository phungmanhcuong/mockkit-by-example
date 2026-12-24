"""cards.py alone, against a table from mockkit. Here, and only here, it matters how a card is stored."""

from dataclasses import replace
from datetime import date

import pytest
from giftcards.cards import Cards, Changed
from giftcards.rules import Card

pytestmark = pytest.mark.mockkit("mocks/cards.json")
CARD = Card("c-1", 5000, date(2027, 6, 30))


def test_read(mockkit):
    assert Cards("cards").get("c-1") == CARD
    assert Cards("cards").get("c-9") is None


def test_what_is_written_can_be_read(mockkit):
    after = replace(CARD, cents=2000, used_for={"o-1": 3000})
    Cards("cards").save(CARD, after)
    assert Cards("cards").get("c-1") == after


def test_somebody_else_wrote_first(mockkit):
    cards = Cards("cards")
    cards.save(CARD, replace(CARD, cents=1))
    with pytest.raises(Changed):
        cards.save(CARD, replace(CARD, cents=2000))
    assert cards.get("c-1").cents == 1
