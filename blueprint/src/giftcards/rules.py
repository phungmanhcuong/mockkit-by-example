"""What is right and what is not. Values in, values out: no AWS, no web, no clock, no settings.

Whoever wants to know how gift cards work reads this file. Whoever changes it needs no mock.
"""

from dataclasses import dataclass, field, replace
from datetime import date

SMALLEST = 100  # cents


@dataclass(frozen=True)
class Card:
    id: str
    cents: int
    until: date
    used_for: dict[str, int] = field(default_factory=dict)  # order -> cents


class Refused(Exception):
    """The customer cannot have this. The text is for them."""


def redeem(card: Card, order: str, due: int, today: date) -> tuple[Card, int]:
    """The card after paying for an order, and what the card pays. The same order again changes nothing."""
    if order in card.used_for:
        return card, card.used_for[order]
    if today > card.until:
        raise Refused(f"the card ended on {card.until}")
    if card.cents == 0:
        raise Refused("the card is empty")
    if due < SMALLEST:
        raise Refused("the order is too small for a card")
    paid = min(card.cents, due)
    return replace(card, cents=card.cents - paid, used_for={**card.used_for, order: paid}), paid
