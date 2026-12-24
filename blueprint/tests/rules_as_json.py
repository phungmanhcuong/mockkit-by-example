"""Lets giftcard_rules.cases.json write a card as plain values."""

from datetime import date

from giftcards import rules


def redeem(cents, due, today="2026-12-24", used_for=None):
    card = rules.Card("c-1", cents, date(2027, 6, 30), used_for or {})
    after, paid = rules.redeem(card, "o-1", due, date.fromisoformat(today))
    return {"paid": paid, "left": after.cents}
