"""One transaction over several items, two customers who want the same seat, and a hold that runs out."""

from datetime import UTC, datetime

import pytest
from mockkit import sources

pytestmark = pytest.mark.mockkit("mocks/show.json")


@pytest.fixture(autouse=True)
def frozen(mockkit):
    """The function sees the clock of the test, which stands still until the test moves it."""
    mockkit.clock.set(datetime(2026, 12, 24, 20, 0, tzinfo=UTC))
    with mockkit.clock.frozen():
        yield


def token(customer):
    return {"jwt": {"claims": {"sub": customer}, "scopes": None}}


@pytest.fixture
def book(run):
    def send(*seats, customer="ann", key="k-1", show="hamlet", **more):
        event = sources.http_api(
            "POST",
            "/bookings",
            json={"show": show, "seats": list(seats)},
            headers={"idempotency-key": key} if key else {},
            route="POST /bookings",
            authorizer=token(customer),
        )
        return run(event, **more)

    return send


@pytest.fixture
def pay(run):
    def send(booking, customer="ann"):
        path, route = f"/bookings/{booking}/payment", "POST /bookings/{id}/payment"
        return run(sources.http_api("POST", path, route=route, authorizer=token(customer)))

    return send


@pytest.fixture
def owners(mockkit):
    """Who has which seat: {"A1": "ann"}."""

    def who():
        customers = {b["pk"]: b["customer"] for b in mockkit.items("bookings")}
        return {s["sk"]: customers[s["booking"]] for s in mockkit.items("seats") if "booking" in s}

    return who


def test_two_seats_are_held_and_then_sold(book, pay, owners):
    held = book("A1", "A2")
    assert (held.status, held.json()["state"]) == (201, "HELD")
    assert pay(held.json()["pk"]).json()["state"] == "SOLD"
    assert owners() == {"A1": "ann", "A2": "ann"}


def test_one_seat_is_gone_and_none_is_taken(book, owners):
    """The reasons of the refused transaction come in the order of its items: that is how A2 is named."""
    book("A2", customer="bob")
    answer = book("A1", "A2", "A3")
    assert (answer.status, answer.json()["seats"]) == (409, ["A2"])
    assert owners() == {"A2": "bob"}


@pytest.mark.parametrize("customers", [2, 10])
def test_many_want_the_last_seat(book, mockkit, owners, customers):
    answers = mockkit.together(customers, lambda n: book("A1", customer=f"c-{n}", key=f"k-{n}").status)
    assert sorted(answers) == [201] + [409] * (customers - 1)
    assert len(mockkit.items("bookings")) == 1
    assert len(owners()) == 1


def test_overlapping_wishes(book, mockkit, owners):
    """A1 A2, A2 A3 and A3 A1: only one of them can have both. Nobody ends with a single seat."""
    wishes = [("A1", "A2"), ("A2", "A3"), ("A3", "A1")]
    answers = mockkit.together(3, lambda n: book(*wishes[n], customer=f"c-{n}", key=f"k-{n}").status)
    assert sorted(answers) == [201, 409, 409]
    assert len(set(owners().values())) == 1
    assert len(owners()) == 2


def conflict(times):
    """What DynamoDB answers while another transaction holds one of the items."""
    reasons = [
        {"Code": "None"},
        {"Code": "TransactionConflict", "Message": "Transaction is ongoing for the item"},
    ]
    error = {
        "code": "TransactionCanceledException",
        "message": "Transaction cancelled, please refer cancellation reasons for specific reasons",
        "extra": {"CancellationReasons": reasons},
    }
    return {
        "aws": [{"service": "dynamodb", "operation": "TransactWriteItems", "error": error, "times": times}]
    }


@pytest.mark.mockkit(weather="calm")  # it counts calls
@pytest.mark.parametrize(("times", "status"), [(3, 201), (4, 503)])
def test_a_conflict_is_no_refusal(book, app, mockkit, monkeypatch, times, status):
    """The seat may still be free, so the function tries again; boto3 does not do that by itself."""
    monkeypatch.setattr(app.time, "sleep", lambda seconds: None)
    mockkit.load_doc(conflict(times))
    assert book("A1").status == status


def test_the_answer_got_lost_and_the_customer_sends_again(book, mockkit):
    first, again = book("A1", "A2"), book("A1", "A2")
    assert (first.status, again.status) == (201, 200)
    assert first.json() == again.json()
    assert len(mockkit.items("bookings")) == 1


def test_the_same_key_for_other_seats(book, owners):
    book("A1")
    assert book("A2").status == 422
    assert owners() == {"A1": "ann"}


def test_the_same_key_of_another_customer(book, owners):
    book("A1")
    assert book("A2", customer="bob").status == 201
    assert owners() == {"A1": "ann", "A2": "bob"}


def test_a_hold_runs_out(book, pay, mockkit, owners):
    """After ten minutes Bob may have the seat, and Ann's late payment does not take it back."""
    ann = book("A1").json()["pk"]
    mockkit.clock.advance(minutes=10)
    assert book("A1", customer="bob").status == 409  # the last second still counts
    mockkit.clock.advance(seconds=1)
    assert book("A1", customer="bob").status == 201
    assert pay(ann).status == 410
    assert owners() == {"A1": "bob"}


def test_a_payment_after_ten_minutes(book, pay, mockkit):
    """Nobody else has the seat yet, but the customer was told ten minutes."""
    ann = book("A1").json()["pk"]
    mockkit.clock.advance(minutes=10, seconds=1)
    assert pay(ann).status == 410


def test_a_sold_seat_stays_sold(book, pay, mockkit):
    pay(book("A1").json()["pk"])
    mockkit.clock.advance(days=300)
    assert book("A1", customer="bob").status == 409


def test_the_payment_is_reported_twice(book, pay):
    booking = book("A1").json()["pk"]
    assert [pay(booking).status, pay(booking).status] == [200, 200]


def test_a_payment_for_the_booking_of_another(book, pay):
    assert pay(book("A1").json()["pk"], customer="bob").status == 404


def test_a_seat_that_is_not_there(book, mockkit):
    """An update makes a missing item. Without `attribute_exists` the show would get a new seat."""
    assert book("Z9").json()["seats"] == ["Z9"]
    assert len(mockkit.items("seats")) == 4


@pytest.mark.parametrize("seats", [[], ["A1", "A1"], [f"A{n}" for n in range(9)], [""], [1]])
def test_a_wrong_wish(book, mockkit, seats):
    assert book(*seats).status == 400
    assert mockkit.calls == []


def test_a_wish_without_a_key(book):
    assert book("A1", key=None).status == 400


def test_the_table_cannot_be_reached(book, role, owners):
    assert book("A1", policy=role(without="dynamodb:PutItem")).status == 503
    assert owners() == {}


def test_the_role_fits(book, pay, mockkit):
    pay(book("A1").json()["pk"])
    assert [line for line in mockkit.unused_permissions() if "logs:" not in line] == []
