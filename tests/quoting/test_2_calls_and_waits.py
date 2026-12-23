"""A calls B and waits for the answer. B is the real function, or an answer written down."""

import pytest
from mockkit import sources

from quotes import call

pytestmark = pytest.mark.mockkit("mocks/world.json", weather="calm")  # these tests count calls

TAX = "tax:live"


def fails(kind, message):
    """What `Invoke` answers when the function raised: status 200, and the error as the payload."""
    error = {"errorType": kind, "errorMessage": message, "requestId": "r-1", "stackTrace": []}
    return {"StatusCode": 200, "FunctionError": "Unhandled", "Payload": error}


def test_a_calls_the_real_b_and_c(ask, real):
    """quote -> discount, then quote -> tax. Each runs with its own role."""
    real("discount", TAX)
    answer = ask(("kettle", 2), ("teapot", 1))
    assert answer.status == 200
    body = answer.json()
    assert (body["net_cents"], body["tax_cents"], body["total_cents"]) == (10_300, 1_957, 12_257)


def test_a_calls_a_b_that_is_written_down(ask, real, mockkit):
    """For a function that belongs to another team: only its answer is known."""
    real("discount")
    one_cent = {"Payload": {"tax_cents": 1}}
    mockkit.answer("lambda.Invoke", lambda request: one_cent, match={"FunctionName": TAX})
    assert ask(("teapot", 1)).json()["total_cents"] == 1_901


def test_what_b_was_asked(ask, real, asked):
    """`:live` is the alias: without it, A would use whatever was deployed last."""
    real("discount", TAX)
    ask(("kettle", 1))
    assert asked("tax:live") == [{"country": "DE", "net_cents": 4_200}]


@pytest.mark.parametrize(
    ("lines", "country", "message"),
    [
        ([("sofa", 1)], "DE", "no such product: sofa"),
        ([("kettle", 1)], "XX", "we do not sell to: XX"),
    ],
)
def test_b_fails_and_the_call_still_says_200(ask, asked, real, lines, country, message):
    """Code that looks at the status only would take the error for a price."""
    real("discount", *([TAX] if country == "XX" else []))
    answer = ask(*lines, country=country)
    assert (answer.status, answer.json()) == (400, {"error": message})
    assert asked("audit") == []


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("KeyError", "'TAX_PERCENT'"),
        ("Sandbox.Timedout", "RequestId: r-1 Error: Task timed out after 10.00 seconds"),
        ("Runtime.OutOfMemory", "RequestId: r-1 Error: Runtime exited with error: signal: killed"),
    ],
)
def test_b_breaks(ask, real, mockkit, kind, message):
    """Not the customer's mistake, and the customer does not read what broke."""
    real("discount")
    mockkit.answer("lambda.Invoke", lambda request: fails(kind, message), match={"FunctionName": TAX})
    answer = ask(("kettle", 1))
    assert (answer.status, answer.json()) == (502, {"error": "no price at the moment"})


def test_b_answers_something_else(ask, real, mockkit):
    """B was changed and A was not told. A must not sell without tax: no answer is better than a wrong one."""
    real("discount")
    mockkit.answer("lambda.Invoke", lambda request: {"Payload": {"tax": 798}}, match={"FunctionName": TAX})
    with pytest.raises(KeyError, match="tax_cents"):
        ask(("kettle", 1))


def test_b_is_busy_for_a_moment(ask, real, refuses, mockkit):
    """Too many functions run: boto3 waits and tries again by itself."""
    refuses("discount", "TooManyRequestsException", 429, times=2)
    real("discount", TAX)
    assert ask(("kettle", 1)).status == 200
    tries = mockkit.verify("lambda.Invoke", times=3, match={"FunctionName": "discount"})
    assert [t.attempt for t in tries] == [1, 2, 3]


@pytest.mark.parametrize(
    ("code", "status", "tries"),
    [
        ("TooManyRequestsException", 429, 3),
        ("ServiceException", 500, 3),
        ("ResourceNotFoundException", 404, 1),
    ],
)
def test_b_cannot_be_called(ask, refuses, mockkit, code, status, tries):
    refuses("discount", code, status, times=tries)
    answer = ask(("kettle", 1))
    assert (answer.status, answer.headers["retry-after"]) == (503, "5")
    mockkit.verify("lambda.Invoke", times=tries)


def test_a_large_basket_is_split(ask, real, asked):
    """35 lines are 4 calls of `discount`, and one of `tax` with their sum."""
    real("discount", TAX)
    assert ask(*[("teapot", 1)] * 35).json()["net_cents"] == 35 * 1_900
    assert sorted(len(a["lines"]) for a in asked("discount")) == [5, 10, 10, 10]
    assert [a["net_cents"] for a in asked(TAX)] == [66_500]


def test_the_parts_are_priced_at_the_same_time(ask, real, mockkit):
    """`meet` lets the four calls wait for each other. One after the other, they would never meet."""
    real("discount", TAX)
    mockkit.meet("lambda.Invoke", 4, match={"FunctionName": "discount"})
    assert ask(*[("teapot", 1)] * 40).status == 200


def test_a_call_without_a_run(mockkit):
    """`DryRun` asks whether the function is there and may be called."""
    mockkit.answer("lambda.Invoke", lambda request: pytest.fail("it ran"), match={"FunctionName": TAX})
    assert call.client().invoke(FunctionName=TAX, InvocationType="DryRun")["StatusCode"] == 204


@pytest.mark.parametrize(
    "body",
    [
        "",
        "no json",
        "[]",
        '{"country": "DE", "lines": []}',
        '{"country": 5, "lines": [{"sku": "kettle", "qty": 1}]}',
        '{"country": "DE", "lines": [{"sku": "kettle"}]}',
        '{"country": "DE", "lines": [{"sku": "../kettle", "qty": 1}]}',
        '{"country": "DE", "lines": [{"sku": "kettle", "qty": 0}]}',
        '{"country": "DE", "lines": [{"sku": "kettle", "qty": true}]}',
    ],
)
def test_a_wrong_request_calls_nobody(run, mockkit, body):
    assert run("quote", sources.http_api("POST", "/quotes", body=body, route="POST /quotes")).status == 400
    assert mockkit.calls == []
