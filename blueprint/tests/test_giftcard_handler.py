"""All files together, as API Gateway calls them, with the function's own role.

Few tests, because the rules, the table and the shop have theirs. These find what only shows when the parts
meet: a name in the wrong place, a missing permission, an error nobody turns into an answer.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from giftcards.handler import handler

pytestmark = pytest.mark.mockkit("mocks/whole.json")
ROLE = json.loads((Path(__file__).parents[1] / "role.json").read_text(encoding="utf-8"))


@pytest.fixture
def post(mockkit):
    mockkit.clock.set(datetime(2026, 12, 24, 20, 0, tzinfo=UTC))

    def send(body=None, role=ROLE):
        text = json.dumps(body or {"card": "c-1", "order": "o-1"})
        with mockkit.clock.frozen():
            answer = mockkit.invoke(handler, {"body": text}, policy=role)
        return answer["statusCode"], json.loads(answer["body"])

    return send


def test_a_card_pays(post, mockkit):
    assert post() == (200, {"paid_cents": 3000})
    (card,) = mockkit.items("cards")
    assert card == {"pk": "c-1", "cents": 2000, "until": "2027-06-30", "used_for": {"o-1": 3000}}


def test_the_customer_clicks_twice(post, mockkit):
    """Both read the card before one of them writes."""
    mockkit.meet("dynamodb.GetItem", 2)
    assert mockkit.together(2, lambda _: post()) == [(200, {"paid_cents": 3000})] * 2
    assert mockkit.items("cards")[0]["cents"] == 2000


def test_a_no_is_409(post):
    assert post({"card": "c-9", "order": "o-1"}) == (409, {"error": "there is no such card"})


def test_nonsense_is_400(post):
    assert post({"card": "c-1"})[0] == 400


def test_trouble_is_503(post, mockkit, capsys):
    mockkit.load_doc({"http": [{"path": "/orders/o-2", "status": 500}]})
    assert post({"card": "c-1", "order": "o-2"}) == (503, {"error": "please try again"})
    assert "status 500" in capsys.readouterr().out


def test_a_card_that_changes_all_the_time_is_503(post, mockkit):
    error = {"code": "ConditionalCheckFailedException", "message": "no"}
    mockkit.load_doc({"aws": [{"service": "dynamodb", "operation": "UpdateItem", "error": error}]})
    assert post() == (503, {"error": "please try again"})


def test_the_role_has_nothing_to_spare(post, mockkit):
    post()
    assert mockkit.unused_permissions() == []
