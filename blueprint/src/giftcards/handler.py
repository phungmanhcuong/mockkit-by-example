"""The door: takes the event apart, puts the parts together, makes an answer. No rule is in here."""

import json
from datetime import UTC, datetime
from typing import Any

from giftcards import work
from giftcards.cards import Cards, Changed
from giftcards.rules import Refused
from giftcards.settings import Settings
from giftcards.shop import NoAnswer, Shop


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    try:
        body = json.loads(event["body"])
        card, order = str(body["card"]), str(body["order"])
    except (KeyError, TypeError, ValueError):
        return reply(400, error="send a card and an order")
    settings = Settings.read()
    try:
        paid = work.redeem(
            card,
            order,
            cards=Cards(settings.cards_table),
            shop=Shop(settings.shop_url),
            today=datetime.now(UTC).date(),
        )
    except Refused as e:
        return reply(409, error=str(e))
    except (NoAnswer, Changed) as e:
        print(json.dumps({"error": type(e).__name__, "why": str(e)}))
        return reply(503, error="please try again")
    return reply(200, paid_cents=paid)


def reply(status: int, **body: Any) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }
