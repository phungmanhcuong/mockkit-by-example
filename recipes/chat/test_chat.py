"""WebSockets: the function answers through a second AWS service, to many at once, and some are gone."""

import json

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/room.json", weather="calm")


def event(route, connection="c-ann", body=None, query=None):
    """What API Gateway sends for a WebSocket API. mockkit has no builder for it."""
    context = {
        "routeKey": route,
        "connectionId": connection,
        "connectedAt": 1_798_056_000_000,
        "messageId": "m-1",
        "domainName": "abc123.execute-api.us-east-1.amazonaws.com",
        "stage": "live",
        "eventType": {"$connect": "CONNECT", "$disconnect": "DISCONNECT"}.get(route, "MESSAGE"),
    }
    return {"requestContext": context, "queryStringParameters": query, "body": body, "isBase64Encoded": False}


@pytest.fixture
def say(run):
    def send(text, **more):
        return run(event("say", body=json.dumps({"action": "say", "text": text})), **more)["statusCode"]

    return send


@pytest.fixture
def gateway(mockkit):
    """API Gateway. `gateway(gone=["c-bob"])` cannot reach Bob. The answer: who got what."""
    inbox = {}

    def start(gone=(), broken=()):
        for name, code in [
            *((g, "GoneException") for g in gone),
            *((b, "ForbiddenException") for b in broken),
        ]:
            error = {"code": code, "message": code}
            match = {"ConnectionId": name}
            entry = {"service": "apigatewaymanagementapi", "operation": "PostToConnection", "match": match}
            mockkit.load_doc({"aws": [{**entry, "error": error}]})

        def post(request):
            data = request["Data"]
            inbox.setdefault(request["ConnectionId"], []).append(
                data if isinstance(data, dict) else json.loads(data)
            )
            return {}

        mockkit.answer("apigatewaymanagementapi.PostToConnection", post, lenient=True)
        return inbox

    return start


def test_everybody_else_in_the_room_gets_the_message(say, gateway):
    inbox = gateway()
    assert say("Tea is ready") == 200
    message = {"from": "Ann", "text": "Tea is ready", "id": "m-1"}
    assert inbox == {"c-bob": [message], "c-cem": [message]}


def test_one_is_gone(say, gateway, mockkit):
    """Bob closed his laptop. Cem still gets the message, and the table forgets Bob."""
    inbox = gateway(gone=["c-bob"])
    assert say("Tea is ready") == 200
    assert list(inbox) == ["c-cem"]
    assert {c["pk"] for c in mockkit.items("connections")} == {"c-ann", "c-cem", "c-dora"}


def test_one_cannot_be_reached_for_another_reason(say, gateway, mockkit, capsys):
    """That says nothing about the connection, so it stays on record."""
    inbox = gateway(broken=["c-bob"])
    assert say("Tea is ready") == 200
    assert list(inbox) == ["c-cem"]
    assert len(mockkit.items("connections")) == 4
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {
        "room": "kitchen",
        "sent": 1,
        "gone": 0,
        "failed": 1,
    }


def test_api_gateway_is_busy_for_a_moment(say, gateway, mockkit):
    entry = {"service": "apigatewaymanagementapi", "operation": "PostToConnection", "times": 1}
    mockkit.load_doc(
        {"aws": [{**entry, "error": {"code": "LimitExceededException", "message": "slow down"}}]}
    )
    inbox = gateway()
    say("Tea is ready")
    assert set(inbox) == {"c-bob", "c-cem"}


@pytest.fixture
def crowd():
    """`crowd(120)`: so many more people are in the kitchen."""

    def come(count):
        with boto3.resource("dynamodb").Table("connections").batch_writer() as batch:
            for n in range(count):
                batch.put_item(Item={"pk": f"c-{n:03}", "room": "kitchen", "name": f"Guest {n}"})

    return come


def test_a_room_in_two_pages(say, gateway, mockkit):
    """DynamoDB answers with a part and a key to go on. Who does not look forgets half of the room."""
    entry = {"service": "dynamodb", "operation": "Query", "plain": True, "strict_pages": True}
    first = {"Items": [{"pk": "c-bob"}], "LastEvaluatedKey": {"pk": "c-bob", "room": "kitchen"}}
    second = {"Items": [{"pk": "c-cem"}, {"pk": "c-ann"}]}
    mockkit.load_doc({"aws": [{**entry, "response": first}, {**entry, "response": second}]})
    inbox = gateway()
    say("Tea is ready")
    assert set(inbox) == {"c-bob", "c-cem"}


def test_a_full_room_is_served_ten_at_a_time(say, gateway, crowd, mockkit, app):
    """`meet` holds ten calls until all ten are there. One after the other, they would never meet."""
    crowd(120)
    inbox = gateway()
    mockkit.meet("apigatewaymanagementapi.PostToConnection", app.AT_ONCE)
    say("Tea is ready")
    assert len(inbox) == 122
    assert all(len(messages) == 1 for messages in inbox.values())


def test_come_and_go(run, mockkit):
    assert run(event("$connect", "c-new", query={"room": "garden", "name": "Eve"}))["statusCode"] == 200
    (eve,) = [c for c in mockkit.items("connections") if c["pk"] == "c-new"]
    assert eve == {"pk": "c-new", "room": "garden", "name": "Eve", "expires": 1_798_142_400}
    for _ in range(2):  # API Gateway may say it twice, or not at all
        assert run(event("$disconnect", "c-new"))["statusCode"] == 200
    assert len(mockkit.items("connections")) == 4


@pytest.mark.parametrize(
    "query", [None, {}, {"room": "garden"}, {"name": "Eve"}, {"room": "", "name": "Eve"}]
)
def test_no_connection_without_a_room_and_a_name(run, mockkit, query):
    assert run(event("$connect", query=query))["statusCode"] == 400
    assert mockkit.calls == []


@pytest.mark.parametrize(
    "body", ["", "tea", "[]", '{"text": 5}', '{"text": ""}', json.dumps({"text": "x" * 100_001})]
)
def test_a_message_that_is_none(run, gateway, body):
    """Only the sender hears about it."""
    inbox = gateway()
    assert run(event("say", body=body))["statusCode"] == 200
    assert inbox == {"c-ann": [{"error": "a text, please"}]}


def test_somebody_who_is_not_in_a_room(run):
    assert run(event("say", "c-nobody", body='{"text": "hello"}'))["statusCode"] == 403


def test_a_route_nobody_knows(run):
    assert run(event("shout"))["statusCode"] == 404


def test_the_role_fits(run, say, gateway, to_spare):
    """AWS's list does not say which action `PostToConnection` needs, so mockkit cannot check that one."""
    gateway(gone=["c-bob"])
    run(event("$connect", "c-new", query={"room": "kitchen", "name": "Eve"}))
    say("Tea is ready")
    assert to_spare() == ["execute-api:ManageConnections"]
