"""Several Lambdas at the same moment. Each thread stands for one of them.

Where the order of two steps decides, the test does not hope for a lucky moment: an answer of mockkit waits
until all threads have come that far. Equal requests, messages and invoice events were also raced on AWS, with
the same results (2026-12-23).
"""

import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import boto3
import pytest
import roles
from atomic import one_write_at_a_time
from botocore.exceptions import ClientError
from mockkit import sources

from orders import api, invoice, mail, worker

# calm: these tests count calls, and make their own trouble
pytestmark = pytest.mark.mockkit("mocks/concurrent/world.json", weather="calm")
WAIT = 10  # seconds until a thread that waits for the others gives up


@pytest.fixture
def together(monkeypatch, mockkit):
    """Run fn(0), fn(1), ... at the same moment; their results. An error in a thread fails the test."""
    lock = threading.Lock()  # threads share one boto3 session, which must not make two clients at once

    def one_by_one(make):
        def locked(*args, **kwargs):
            with lock:
                return make(*args, **kwargs)

        return locked

    monkeypatch.setattr(boto3, "client", one_by_one(boto3.client))
    monkeypatch.setattr(boto3, "resource", one_by_one(boto3.resource))

    def run(count, fn):
        start = threading.Barrier(count)

        def one(n):
            start.wait(WAIT)
            return fn(n)

        # one `as_role` around all: mockkit keeps it in one flag, which overlapping threads can leave on
        with mockkit.as_role(), one_write_at_a_time(), ThreadPoolExecutor(count) as pool:
            return list(pool.map(one, range(count)))

    return run


def post(mockkit, key, sku="kettle", qty=2):
    event = sources.http_api(
        "POST",
        "/orders",
        json={"sku": sku, "qty": qty},
        route="POST /orders",
        headers={"idempotency-key": key},
    )
    return mockkit.invoke(api.handler, event)


def ship(mockkit, *order_ids):
    records = [{"messageId": i, "body": json.dumps({"order_id": i})} for i in order_ids]
    return mockkit.invoke(worker.handler, {"Records": records})["batchItemFailures"]


def orders():
    return {o["pk"]: o for o in boto3.resource("dynamodb").Table("orders").scan()["Items"]}


def all_read_before_one_writes(mockkit, count, order):
    """Hold every read of the order until `count` of them are there: then nobody has written yet."""
    everyone = threading.Barrier(count)

    def read(request):
        everyone.wait(WAIT)
        return {"Item": order}

    mockkit.answer("dynamodb.GetItem", read, plain=True, times=count)


# --- the API


@pytest.mark.mockkit(policy=roles.policy("api"))
def test_ten_equal_requests_make_one_order(mockkit, together):
    """An impatient customer, or a client that tries again too early."""
    answers = together(10, lambda n: post(mockkit, "k-1"))
    assert Counter(a.status for a in answers) == {201: 1, 200: 9}
    (order_id,) = {a.json()["id"] for a in answers}
    assert order_id in orders()
    assert len(orders()) == 3  # and the two that were there


@pytest.mark.mockkit(policy=roles.policy("api"))
def test_one_key_for_two_orders_at_once(mockkit, together):
    """One of them wins, no matter which. The other customer is told, and gets no foreign order."""
    answers = together(2, lambda n: post(mockkit, "k-1", qty=n + 1))
    assert sorted(a.status for a in answers) == [201, 409]
    (winner,) = [n for n, a in enumerate(answers) if a.status == 201]
    assert orders()[answers[winner].json()["id"]]["qty"] == winner + 1


@pytest.mark.mockkit(policy=roles.policy("api", "worker"))
def test_twenty_orders_in_four_workers(mockkit, together):
    """Different orders at once: each gets its own label."""
    ids = [a.json()["id"] for a in together(20, lambda n: post(mockkit, f"k-{n}"))]
    assert len(set(ids)) == 20
    assert together(4, lambda n: ship(mockkit, *ids[n * 5 : n * 5 + 5])) == [[]] * 4
    assert {i: orders()[i]["label"] for i in ids} == {i: f"L-{i}" for i in ids}


@pytest.mark.mockkit(policy=roles.policy("api", "worker"))
def test_the_order_can_be_read_while_it_is_shipped(mockkit, together):
    """The reader comes while the worker waits for the slow carrier, and sees a whole order: NEW, no label."""

    boto3.resource("dynamodb").Table("orders").put_item(
        Item={"pk": "slow", "sku": "kettle", "qty": 1, "status": "NEW"}
    )

    def read():
        event = sources.http_api("GET", "/orders/slow", route="GET /orders/{id}")
        return mockkit.invoke(api.handler, event).json()

    def one(n):
        if n == 0:
            return ship(mockkit, "slow")
        mockkit.verify("POST /v1/labels", timeout=WAIT)  # waits until the worker's request has come
        return read()

    back, seen = together(2, one)
    assert (back, seen) == ([], {"id": "slow", "sku": "kettle", "qty": 1, "status": "NEW"})
    assert (read()["status"], read()["label"]) == ("SHIPPED", "L-slow")


# --- the same message in several workers


@pytest.mark.parametrize("count", [2, 6])
@pytest.mark.mockkit(policy=roles.policy("worker"))
def test_workers_with_the_same_message_ship_once(mockkit, together, count):
    """All read NEW, all ask the carrier, one writes. Only the key they share keeps it to one label:
    on AWS, six workers asked five times."""
    all_read_before_one_writes(mockkit, count, {"pk": "o-1", "sku": "kettle", "qty": 2, "status": "NEW"})
    assert together(count, lambda n: ship(mockkit, "o-1")) == [[]] * count
    calls = mockkit.verify("POST /v1/labels", times=count)
    assert {c.request["headers"]["idempotency-key"] for c in calls} == {"o-1"}
    assert orders()["o-1"]["label"] == "L-o-1"


@pytest.mark.mockkit("mocks/concurrent/two_minds.json", policy=roles.policy("worker"))
def test_a_carrier_of_two_minds_leaves_a_whole_order(mockkit, together):
    """One worker is sold a label, the other is refused. The first to write decides."""
    all_read_before_one_writes(mockkit, 2, {"pk": "o-1", "sku": "kettle", "qty": 2, "status": "NEW"})
    assert together(2, lambda n: ship(mockkit, "o-1")) == [[], []]
    order = {k: v for k, v in orders()["o-1"].items() if k in ("status", "label", "reason")}
    assert order in (
        {"status": "SHIPPED", "label": "L-1"},
        {"status": "REJECTED", "reason": "too heavy"},
    )


# --- the same event in several functions


@pytest.mark.mockkit(policy=roles.policy("invoice"))
def test_ten_equal_events_write_one_invoice(mockkit, together):
    boto3.client("s3").put_bucket_versioning(  # as in Terraform; without it a second write would not show
        Bucket="documents", VersioningConfiguration={"Status": "Enabled"}
    )
    event = {"detail": {"id": "o-9", "sku": "kettle", "qty": 2, "label": "L-9"}}
    together(10, lambda n: mockkit.invoke(invoice.handler, event))
    versions = boto3.client("s3").list_object_versions(Bucket="documents", Prefix="invoices/o-9.json")
    assert len(versions["Versions"]) == 1


INVOICE = sources.s3("ObjectCreated:Put", "documents", "invoices/o-2.json")


@pytest.mark.mockkit("mocks/concurrent/mail.json", policy=roles.policy("mail"))
def test_ten_equal_events_send_one_mail(mockkit, together):
    together(10, lambda n: mockkit.invoke(mail.handler, INVOICE))
    mockkit.verify("sesv2.SendEmail")
    assert orders()["o-2"]["mailed"] is True


@pytest.mark.mockkit(policy=roles.policy("mail"))
def test_a_mail_that_fails_while_another_run_skips_it_is_not_lost(mockkit, together):
    """Run 0 claims the mail, run 1 sees that and leaves, run 0's mail is refused: its next try sends it."""
    claimed, skipped = threading.Event(), threading.Event()
    tries = []

    def send(request):
        tries.append(request)
        if len(tries) > 1:
            return {"MessageId": "m-1"}
        claimed.set()
        assert skipped.wait(WAIT)
        raise ClientError({"Error": {"Code": "TooManyRequestsException", "Message": "later"}}, "SendEmail")

    mockkit.answer("sesv2.SendEmail", send)

    def one(n):
        if n == 0:
            with pytest.raises(ClientError, match="later"):
                mockkit.invoke(mail.handler, INVOICE)
        else:
            assert claimed.wait(WAIT)
            mockkit.invoke(mail.handler, INVOICE)
            skipped.set()

    together(2, one)
    assert "mailed" not in orders()["o-2"]
    mockkit.invoke(mail.handler, INVOICE)  # Lambda's next try of run 0
    assert len(tries) == 2
    assert orders()["o-2"]["mailed"] is True
