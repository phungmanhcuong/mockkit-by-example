"""What the tests of the quotes share: the world, and the functions that are asked, each with its own role."""

import json

import boto3
import pytest
import quotes_roles
from botocore.exceptions import ClientError
from mockkit import sources

from quotes import audit, call, discount, quote, reprice, tax

HANDLERS = {"tax": tax, "discount": discount, "audit": audit, "quote": quote, "reprice": reprice}


@pytest.fixture(autouse=True)
def a_new_lambda_environment():
    """Lambda keeps a function's memory between calls. Every test starts without it."""
    discount._prices.clear()
    call.client.cache_clear()


@pytest.fixture
def run(mockkit):
    """`run("tax", event)` runs a function as Lambda does: with a context, its variables and its own role."""

    def one(name, event, **more):
        more.setdefault("policy", quotes_roles.policy(name))
        return mockkit.invoke(HANDLERS[name].handler, event, function_name=name, **more)

    return one


@pytest.fixture
def real(mockkit, run):
    """`real("tax:live", "discount")`: who asks one of these functions gets the answer of its real code."""

    def answer(*names, lenient=False, **more):
        for name in names:

            def one(request, name=name):
                try:
                    return {"Payload": run(name.split(":")[0], request["Payload"], **more)}
                except ClientError as e:  # raised by the function: `Invoke` itself went well
                    error = {"errorType": type(e).__name__, "errorMessage": str(e)}
                    return {"FunctionError": "Unhandled", "Payload": error}

            mockkit.answer("lambda.Invoke", one, match={"FunctionName": name}, lenient=lenient)

    return answer


@pytest.fixture
def refuses(mockkit):
    """`refuses("discount", "ServiceException", 500, times=1)`: `Invoke` fails and the function does not run.
    A stub, not a function: boto3 tries again only after an answer that came from AWS."""

    def stub(name, code, status, times):
        error = {"code": code, "status": status, "message": "no"}
        entry = {"service": "lambda", "operation": "Invoke", "match": {"FunctionName": name}}
        mockkit.load_doc({"aws": [{**entry, "error": error, "times": times}]})

    return stub


@pytest.fixture
def ask(run):
    """A customer's request to `quote`."""

    def request(*lines, country="DE", **more):
        basket = {"country": country, "lines": [{"sku": sku, "qty": qty} for sku, qty in lines]}
        return run("quote", sources.http_api("POST", "/quotes", json=basket, route="POST /quotes"), **more)

    return request


@pytest.fixture
def asked(mockkit):
    """`asked("audit")`: what the function was called with, one entry for each call."""

    def payloads(name):
        calls = [c for c in mockkit.calls if c.target == "lambda.Invoke"]
        return [c.request["Payload"] for c in calls if c.request["FunctionName"] == name]

    return payloads


@pytest.fixture
def saved(mockkit):
    """The quotes on record, by id, in plain JSON."""
    return lambda: {q["id"]: json.loads(json.dumps(q, default=int)) for q in mockkit.items("quotes")}


@pytest.fixture
def old_quotes():
    """`old_quotes(12)`: quotes on record from before the kettle became dearer."""

    def put(count):
        table = boto3.resource("dynamodb").Table("quotes")
        for n in range(count):
            line = {"sku": "kettle", "qty": 1}
            item = {"id": f"q-{n:03}", "version": 1, "country": "DE", "lines": [line], "net_cents": 4_000}
            table.put_item(Item={**item, "tax_cents": 760})

    return put
