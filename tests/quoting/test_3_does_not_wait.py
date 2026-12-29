"""A calls B and goes on. Lambda answers 202, keeps the event, and tries B three times."""

import json

import pytest
import quotes_roles
from botocore.exceptions import ClientError
from mockkit import sources
from mockkit.story import feature

from quotes import audit, reprice

pytestmark = feature("Quotes on record")
world = pytest.mark.mockkit("mocks/world.json", weather="calm")

ASYNCHRONOUS = {"retries": 2, "retry_waits": True, "on_failure": "failures"}  # terraform/quotes.tf


@pytest.fixture
def chain(story):
    """`audit` listens, as in terraform/quotes.tf, with its own role."""
    story.on(
        "lambda:audit",
        "the quote is put on record",
        audit.handler,
        function_name="audit",
        policy=quotes_roles.policy("audit"),
        timeout=10,
        **ASYNCHRONOUS,
    )
    return story


def breaks(mockkit, times):
    """The table is away for so many tries of `audit`."""

    def answer(request):
        raise ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "away"}}, "PutItem")

    mockkit.answer("dynamodb.PutItem", answer, times=times)


@world
@pytest.mark.parametrize("delivery", ["after", "at_once", "twice"])
def test_a_quote_ends_on_record(chain, ask, real, saved, delivery):
    """The event may come later, at once, or twice: one quote on record."""
    chain.delivery = delivery
    real("discount", "tax:live")
    answer = chain.when("Ann asks for a price", ask, ("kettle", 2)).value.json()
    with chain.then("her quote is on record"):
        assert saved() == {
            answer["id"]: {
                "id": answer["id"],
                "version": 1,
                "country": "DE",
                "lines": [{"sku": "kettle", "qty": 2}],
                "net_cents": 8_400,
                "tax_cents": 1_596,
            }
        }


@world
def test_b_fails_and_the_customer_does_not_notice(chain, ask, real, saved, mockkit):
    """The next tries come after one and two minutes."""
    breaks(mockkit, times=2)
    real("discount", "tax:live")
    answer = chain.when("Ann asks while the table is away", ask, ("kettle", 1))
    assert answer.value.status == 200
    assert saved() == {}
    mockkit.clock.advance(minutes=1)
    assert saved() == {}
    mockkit.clock.advance(minutes=2)
    assert list(saved()) == [answer.value.json()["id"]]


@world
def test_b_fails_three_times_and_leaves_a_note(chain, ask, real, saved, mockkit):
    """The note holds the whole event, so somebody can send it again."""
    breaks(mockkit, times=3)
    real("discount", "tax:live")
    answer = chain.when("Ann asks while the table is away", ask, ("kettle", 1)).value.json()
    mockkit.clock.advance(minutes=1)
    mockkit.clock.advance(minutes=2)
    (note,) = map(json.loads, chain.dead_letters("failures"))
    assert note["requestContext"]["approximateInvokeCount"] == 3
    assert note["requestPayload"]["id"] == answer["id"]
    assert saved() == {}
    audit.handler(note["requestPayload"], None)
    assert list(saved()) == [answer["id"]]


@pytest.mark.mockkit("mocks/world.json", weather="calm")
def test_the_event_is_not_taken(ask, real, saved, mockkit):
    """Now nobody tries again later. The customer gets the price all the same."""
    busy = {"code": "TooManyRequestsException", "status": 429}
    mockkit.stub("lambda.Invoke", {"FunctionName": "audit"}, error=busy, times=3)
    real("discount", "tax:live")
    assert ask(("kettle", 1)).status == 200
    mockkit.verify("lambda.Invoke", times=3, match={"FunctionName": "audit"})
    assert saved() == {}


@world
def test_an_old_event_after_a_newer_one(run, saved):
    """Events do not come in order. The newer version stays."""
    base = {"id": "q-1", "country": "DE", "lines": [], "tax_cents": 0}
    for version in (2, 1, 2):
        run("audit", {**base, "version": version, "net_cents": version * 100})
    assert (saved()["q-1"]["version"], saved()["q-1"]["net_cents"]) == (2, 200)


# --- A -> B -> C: the night starts `reprice`, which calls itself with the rest, and both call `audit`


@world
def test_a_starts_b_starts_c(chain, real, saved, asked, mockkit, old_quotes):
    """Every quote takes 100 seconds here, so one run of 15 minutes is not enough for 12 of them."""
    old_quotes(12)
    runs = []

    def slow(event, context):
        runs.append(event)
        return reprice.handler(event, context)

    options = {"function_name": "reprice", "timeout": 900, "policy": quotes_roles.policy("reprice")}
    chain.on("schedule:nightly", "the prices are looked at again", slow, **options, **ASYNCHRONOUS)
    chain.on("lambda:reprice", "the rest follows", slow, **options, **ASYNCHRONOUS)

    def tax(request):
        mockkit.clock.advance(seconds=100)
        return {"Payload": {"tax_cents": 798}}

    mockkit.answer("lambda.Invoke", tax, match={"FunctionName": "tax:live"})
    real("discount")
    chain.when("the night comes", chain.tick, "nightly")
    with chain.then("all quotes have today's price, each changed once"):
        assert {(q["version"], q["net_cents"], q["tax_cents"]) for q in saved().values()} == {(2, 4_200, 798)}
        assert len(saved()) == 12
    with chain.then("it took two runs"):
        assert len(runs) == 2
        assert runs[1] == {"run": 2, "after": "q-008"}
    ids = [a["id"] for a in asked("audit")]
    assert len(set(ids)) == len(ids) == 12


@world
def test_the_event_of_the_schedule(run, real, asked, old_quotes):
    """The event of a schedule has fields of its own; none of them may be taken for `after` or `run`."""
    old_quotes(1)
    real("discount", "tax:live")
    run("reprice", sources.scheduled_rule("nightly"), timeout=900)
    assert [a["id"] for a in asked("audit")] == ["q-000"]
