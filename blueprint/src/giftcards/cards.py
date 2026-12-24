"""The table of cards. The only file that knows DynamoDB: the others get and give `Card`."""

from datetime import date
from typing import Any

import boto3

from giftcards.rules import Card


class Changed(Exception):
    """Somebody else wrote the card after we read it."""


class Cards:
    def __init__(self, table: str) -> None:
        self._table: Any = boto3.resource("dynamodb").Table(table)

    def get(self, card_id: str) -> Card | None:
        item = self._table.get_item(Key={"pk": card_id}, ConsistentRead=True).get("Item")
        if item is None:
            return None
        used_for = {order: int(cents) for order, cents in item.get("used_for", {}).items()}
        return Card(card_id, int(item["cents"]), date.fromisoformat(item["until"]), used_for)

    def save(self, before: Card, after: Card) -> None:
        """Writes the card only if it is still as it was read. A balance alone would do: it only falls."""
        try:
            self._table.update_item(
                Key={"pk": after.id},
                UpdateExpression="SET cents = :new, used_for = :used_for",
                ConditionExpression="cents = :old",
                ExpressionAttributeValues={
                    ":new": after.cents,
                    ":old": before.cents,
                    ":used_for": after.used_for,
                },
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException:
            raise Changed(after.id) from None
