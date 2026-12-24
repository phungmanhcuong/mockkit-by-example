"""The order of the work: ask, decide, write. It gets its parts as arguments and makes none of them.

So it can be read from top to bottom, and a test can give it other parts.
"""

from datetime import date
from typing import Protocol

from giftcards import rules
from giftcards.cards import Changed
from giftcards.rules import Card, Refused

TRIES = 3


class Cards(Protocol):
    def get(self, card_id: str) -> Card | None: ...
    def save(self, before: Card, after: Card) -> None: ...


class Shop(Protocol):
    def due(self, order: str) -> int | None: ...


def redeem(card_id: str, order: str, *, cards: Cards, shop: Shop, today: date) -> int:
    """Pays for an order with a card, as far as the money goes. Returns the cents paid."""
    due = shop.due(order)
    if due is None:
        raise Refused("there is no such order")
    for _ in range(TRIES):
        card = cards.get(card_id)
        if card is None:
            raise Refused("there is no such card")
        after, paid = rules.redeem(card, order, due, today)
        if after == card:
            return paid
        try:
            cards.save(card, after)
        except Changed:
            continue  # read it again: the rules may say something else now
        return paid
    raise Changed(card_id)
