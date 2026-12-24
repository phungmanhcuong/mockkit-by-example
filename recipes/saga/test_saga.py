"""A job in several steps that can stop anywhere. The tests kill the function at each of its notes."""

import json

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/shop.json")

ORDER = {"id": "o-1", "sku": "kettle", "qty": 2, "cents": 8_400, "card": "tok-1", "address": "1 Main St"}
PLACES = {"charges": "/pay/charges", "refunds": "/pay/refunds", "parcels": "/post/parcels"}


@pytest.fixture
def partners(mockkit):
    """`partners(parcels={"status": 422, ...})`: what the companies answer. Without a word they say yes."""

    def say(times=None, **answers):
        for name, answer in answers.items():
            stub = {"method": "POST", "path": PLACES[name], "lenient": True, **answer}
            mockkit.load_doc({"http": [{**stub, "times": times} if times else stub]})

    return say


@pytest.fixture
def shop(story, mockkit, app, role, partners):
    """`shop(order, ...)`: the orders are sent, and the queue brings them until they are done."""
    how = {"batch_size": 10, "report_batch_item_failures": True, "max_receive_count": 5, "timeout": 30}

    def send(*orders):
        partners(**dict.fromkeys(PLACES, {"status": 201, "json": {}}))
        story.on(
            "orders", "the order is carried out", app.handler, policy=role(), function_name="saga", **how
        )
        queue = boto3.client("sqs").get_queue_url(QueueName="orders")["QueueUrl"]
        entries = [{"Id": str(n), "MessageBody": json.dumps(order)} for n, order in enumerate(orders)]
        story.when("orders arrive", boto3.client("sqs").send_message_batch, QueueUrl=queue, Entries=entries)

    return send


@pytest.fixture
def result(mockkit):
    """How it ended: the state of each order, what is in stock, and what the companies did, each key once."""

    def look():
        states = {s["pk"]: s["state"] for s in mockkit.items("sagas")}
        (kettle,) = mockkit.items("stock")
        keys = {call["headers"]["idempotency-key"] for call in mockkit.http.calls}
        return states, kettle["qty"], sorted(keys)

    return look


BAD_ADDRESS = {"status": 422, "json": {"reason": "no such address"}}
SHIPPED = ({"o-1": "DONE"}, 3, ["o-1:charges", "o-1:parcels"])
UNDONE = ({"o-1": "CANCELLED"}, 5, ["o-1:charges", "o-1:parcels", "o-1:refunds"])


def test_all_three_places_say_yes(shop, result):
    shop(ORDER)
    assert result() == SHIPPED


def test_the_last_place_says_no(shop, partners, result, mockkit):
    """The money goes back first, then the kettles."""
    partners(parcels=BAD_ADDRESS)
    shop(ORDER)
    assert result() == UNDONE
    assert mockkit.items("sagas")[0]["reason"] == "no such address"


def test_the_card_is_refused(shop, partners, result):
    """Nothing was paid, so nothing is paid back."""
    partners(charges={"status": 402, "json": {"reason": "card expired"}})
    shop(ORDER)
    assert result() == ({"o-1": "CANCELLED"}, 5, ["o-1:charges"])


def test_not_enough_in_stock(shop, result):
    shop({**ORDER, "qty": 6})
    assert result() == ({"o-1": "CANCELLED"}, 5, [])


@pytest.fixture
def dies(app):
    """`dies(2, "before")`: the function dies once, before or after it writes its note number 2."""

    def at(number, when):
        save, notes = app.save, iter(range(100))

        def note(*args, **changes):
            now = next(notes)
            if (now, when) == (number, "before"):
                raise RuntimeError("the function dies before the note")
            save(*args, **changes)
            if (now, when) == (number, "after"):
                raise RuntimeError("the function dies after the note")

        app.save = note
        return lambda: next(notes)

    return at


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("number", range(3))
def test_it_dies_on_the_way(shop, dies, result, number, when):
    """The queue brings the order again. Wherever it stopped, the end is the same."""
    notes = dies(number, when)
    shop(ORDER)
    assert result() == SHIPPED
    assert notes() == (4 if when == "before" else 3)  # it did die: the lost note was written again


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("number", range(5))
def test_it_dies_while_it_undoes(shop, partners, dies, result, number, when):
    partners(parcels=BAD_ADDRESS)
    dies(number, when)
    shop(ORDER)
    assert result() == UNDONE


@pytest.mark.parametrize("place", ["charges", "parcels"])
@pytest.mark.parametrize("trouble", [{"status": 503}, {"fault": "empty_response"}])
def test_the_answer_of_a_place_is_lost(shop, partners, result, mockkit, place, trouble):
    """Was the card charged or not? The function asks again with the same key, so it does not matter."""
    partners(times=1, **{place: trouble})
    shop(ORDER)
    assert result() == SHIPPED
    assert len(mockkit.verify(f"POST {PLACES[place]}", at_least=2)) >= 2


def test_one_order_does_not_hold_up_the_others(shop, partners, result):
    partners(times=1, charges={"status": 503})
    shop(ORDER, {**ORDER, "id": "o-2", "qty": 1}, {**ORDER, "id": "o-3", "qty": 9})
    states, left, _ = result()
    assert states == {"o-1": "DONE", "o-2": "DONE", "o-3": "CANCELLED"}
    assert left == 2


def test_two_functions_with_the_same_order(run, partners, result, mockkit):
    """SQS may hand it out twice. One of them loses at a note and leaves the order to the other."""
    partners(**dict.fromkeys(PLACES, {"status": 201, "json": {}}))
    event = {"Records": [{"messageId": "m-1", "body": json.dumps(ORDER)}]}
    mockkit.meet("dynamodb.PutItem", 2)
    answers = mockkit.together(2, lambda n: len(run(event)["batchItemFailures"]))
    assert sorted(answers) == [0, 1]
    assert result() == SHIPPED


@pytest.mark.mockkit(weather="rough")
@pytest.mark.parametrize("sold", [True, False])
def test_on_a_bad_day(shop, partners, result, sold):
    if not sold:
        partners(parcels=BAD_ADDRESS)
    shop(ORDER)
    assert result() == (SHIPPED if sold else UNDONE)


def test_the_role_fits(shop, partners, to_spare):
    partners(parcels=BAD_ADDRESS)
    shop(ORDER, {**ORDER, "id": "o-2", "qty": 9})
    assert to_spare() == []
