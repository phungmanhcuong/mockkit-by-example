"""Start here: one Lambda function, tested alone. A handler is a plain function of an event and a context."""

from types import SimpleNamespace

import boto3
import pytest

from quotes import discount, tax

# --- a function that needs nothing: no mockkit


def test_call_the_handler_with_an_event(monkeypatch):
    monkeypatch.setenv("TAX_PERCENT", '{"DE": 19}')
    assert tax.handler({"country": "DE", "net_cents": 10_000}, None) == {"tax_cents": 1_900}


@pytest.mark.parametrize(("net", "expected"), [(0, 0), (2, 0), (3, 1), (50, 10), (100, 19)])
def test_a_table_of_examples(monkeypatch, net, expected):
    """Half a cent goes up: 19 % of 50 is 9.5."""
    monkeypatch.setenv("TAX_PERCENT", '{"DE": 19}')
    assert tax.handler({"country": "DE", "net_cents": net}, None) == {"tax_cents": expected}


def test_an_error_of_the_function(monkeypatch):
    monkeypatch.setenv("TAX_PERCENT", '{"DE": 19}')
    with pytest.raises(tax.UnknownCountry, match="XX"):
        tax.handler({"country": "XX", "net_cents": 1}, None)


# --- what Lambda gives a function: context and environment


@pytest.mark.mockkit("mocks/tax.json")
def test_the_environment_can_stand_in_the_mock_file(mockkit):
    assert mockkit.invoke(tax.handler, {"country": "SG", "net_cents": 1_000}) == {"tax_cents": 90}


@pytest.mark.mockkit
def test_the_context(mockkit):
    """`mockkit.invoke` calls a handler as Lambda does. The time left follows the test's clock."""

    def handler(event, context):
        before = context.get_remaining_time_in_millis()
        mockkit.clock.advance(seconds=4)
        return context.function_name, before, context.get_remaining_time_in_millis()

    assert mockkit.invoke(handler, {}, function_name="tax", timeout=10) == ("tax", 10_000, 6_000)


# --- a function that uses AWS

ONE_KETTLE = {"lines": [{"sku": "kettle", "qty": 1}]}


@pytest.mark.mockkit("mocks/one_price.json")
def test_one_answer_of_aws_written_down(mockkit):
    """The answer is checked against the AWS model, and the test fails if the function never asks for it."""
    assert mockkit.invoke(discount.handler, ONE_KETTLE) == {"net_cents": [4200]}


def test_the_same_answer_in_one_line(mockkit, monkeypatch):
    """Without a file: what the function must ask, and what AWS answers. Good for a short answer."""
    monkeypatch.setenv("PRICES_TABLE", "prices")
    question = {"TableName": "prices", "Key": {"pk": "kettle"}}
    mockkit.stub("dynamodb.GetItem", question, {"Item": {"cents": 4200}})
    assert mockkit.invoke(discount.handler, ONE_KETTLE) == {"net_cents": [4200]}


def test_a_function_says_which_question_fits(mockkit, monkeypatch):
    """A rule instead of a value: one answer for every mug, another one for the kettle."""
    monkeypatch.setenv("PRICES_TABLE", "prices")
    mockkit.stub("dynamodb.GetItem", {"Key": {"pk": "kettle"}}, {"Item": {"cents": 4200}})
    any_mug = {"Key": {"pk": lambda sku: sku.startswith("mug-")}}
    mockkit.stub("dynamodb.GetItem", any_mug, {"Item": {"cents": 100}})
    basket = {"lines": [{"sku": sku, "qty": 1} for sku in ("mug-red", "kettle", "mug-blue")]}
    assert mockkit.invoke(discount.handler, basket) == {"net_cents": [100, 4200, 100]}


@pytest.mark.mockkit("mocks/world.json")
@pytest.mark.parametrize(
    ("qty", "cents"), [(1, 4_200), (9, 37_800), (10, 39_900), (49, 195_510), (50, 189_000)]
)
def test_a_table_with_items(run, qty, cents):
    """The same with a table in memory. Each limit of the discount from both sides."""
    assert run("discount", {"lines": [{"sku": "kettle", "qty": qty}]}) == {"net_cents": [cents]}


@pytest.mark.mockkit("mocks/world.json")
def test_the_table_has_no_such_item(run):
    with pytest.raises(discount.UnknownProduct, match="sofa"):
        run("discount", {"lines": [{"sku": "kettle", "qty": 1}, {"sku": "sofa", "qty": 1}]})


# --- what stays in memory between two calls


@pytest.mark.mockkit("mocks/world.json", weather="calm")
def test_the_second_call_finds_the_price_in_memory(run, mockkit):
    run("discount", ONE_KETTLE)
    run("discount", ONE_KETTLE)
    mockkit.verify("dynamodb.GetItem")  # once


@pytest.mark.mockkit("mocks/world.json", weather="calm")
def test_a_new_price_is_seen_after_five_minutes(run, monkeypatch):
    """An environment can live for hours: what it remembers must grow old."""
    now = 1_000_000.0
    monkeypatch.setattr(discount, "time", SimpleNamespace(time=lambda: now))
    run("discount", ONE_KETTLE)
    boto3.resource("dynamodb").Table("prices").put_item(Item={"pk": "kettle", "cents": 5000})
    now += 299
    assert run("discount", ONE_KETTLE) == {"net_cents": [4200]}
    now += 1
    assert run("discount", ONE_KETTLE) == {"net_cents": [5000]}


@pytest.mark.mockkit("mocks/world.json", weather="calm")
def test_a_new_environment_starts_with_an_empty_memory(run, mockkit):
    """AWS starts one whenever it likes. A test does it by clearing what the module keeps."""
    run("discount", ONE_KETTLE)
    discount._prices.clear()
    run("discount", ONE_KETTLE)
    mockkit.verify("dynamodb.GetItem", times=2)
