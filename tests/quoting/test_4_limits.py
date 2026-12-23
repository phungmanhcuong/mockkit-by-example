"""How much one call may carry, how long a function may run, and a function that calls itself."""

import json

import boto3
import pytest
from botocore.exceptions import ClientError

from quotes import call, quote, reprice

pytestmark = pytest.mark.mockkit("mocks/world.json", weather="calm")

WAITS, DOES_NOT = 6 * 1024 * 1024, 1024 * 1024  # bytes


def payload_of(size):
    """A payload of exactly so many bytes."""
    return {"pad": "x" * (size - len('{"pad": ""}'))}


@pytest.mark.parametrize(("how", "limit"), [(call.ask, WAITS), (call.tell, DOES_NOT)])
def test_the_largest_payload(mockkit, how, limit):
    """6 MB when the caller waits, 1 MB when it does not. One byte more, and the function does not run."""
    mockkit.answer(
        "lambda.Invoke", lambda request: {"Payload": {}}, match={"FunctionName": "f"}, lenient=True
    )
    how("f", payload_of(limit))
    with pytest.raises(ClientError, match="payload is too large") as e:
        how("f", payload_of(limit + 1))
    assert e.value.response["Error"]["Code"] == "RequestEntityTooLargeException"


def test_the_largest_quote_fits(ask, real, mockkit, asked):
    """200 lines with the longest names, priced and put on record. One line more is refused at the door."""
    nine = {"Payload": {"net_cents": [9]}}
    mockkit.answer("lambda.Invoke", lambda request: nine, match={"FunctionName": "discount"})
    real("tax:live")
    lines = [(f"{n:040}", 1000) for n in range(quote.MAX_LINES)]
    assert ask(*lines).status == 200
    (record,) = asked("audit")
    assert len(json.dumps(record)) < DOES_NOT / 10
    assert ask(*lines, ("kettle", 1)).status == 400


def test_a_function_stops_before_its_time_is_up(run, real, asked, mockkit, old_quotes):
    """Lambda would cut it off in the middle of a quote. It leaves 100 seconds and hands the rest on."""
    old_quotes(3)

    def tax(request):
        mockkit.clock.advance(seconds=50)
        return {"Payload": {"tax_cents": 798}}

    mockkit.answer("lambda.Invoke", tax, match={"FunctionName": "tax:live"})
    real("discount")
    run("reprice", {}, timeout=199)
    assert [a["id"] for a in asked("audit")] == ["q-000", "q-001"]
    assert asked("reprice") == [{"run": 2, "after": "q-001"}]


def test_a_list_of_several_pages(run, real, asked, old_quotes):
    """`Scan` gives 25 quotes at a time."""
    old_quotes(60)
    real("discount", "tax:live")
    run("reprice", {}, timeout=900)
    assert [a["id"] for a in asked("audit")] == [f"q-{n:03}" for n in range(60)]
    assert asked("reprice") == []


def test_a_function_that_calls_itself_must_stop(run, asked, old_quotes):
    """Lambda drops the call after about 16 of them, and nobody hears of it. Ours fails first, with a message
    that ends in the queue `failures`."""
    assert reprice.MAX_RUNS < 16
    old_quotes(1)
    with pytest.raises(reprice.TooManyRuns, match="after q-7 have old prices"):
        run("reprice", {"run": reprice.MAX_RUNS + 1, "after": "q-7"}, timeout=900)
    assert asked("audit") == []


def test_a_quote_that_cannot_be_priced_does_not_stop_the_others(run, real, asked, old_quotes):
    """The teapot is still sold, the sofa is not."""
    old_quotes(2)
    boto3.resource("dynamodb").Table("quotes").update_item(
        Key={"id": "q-000"},
        UpdateExpression="SET #l = :l",
        ExpressionAttributeNames={"#l": "lines"},
        ExpressionAttributeValues={":l": [{"sku": "sofa", "qty": 1}]},
    )
    real("discount", "tax:live")
    run("reprice", {}, timeout=900)
    assert [a["id"] for a in asked("audit")] == ["q-001"]


def test_a_price_that_did_not_change_is_left_alone(run, real, asked, old_quotes):
    old_quotes(1)
    real("discount", "tax:live")
    run("reprice", {}, timeout=900)
    run("audit", asked("audit")[0])
    run("reprice", {}, timeout=900)
    assert len(asked("audit")) == 1
