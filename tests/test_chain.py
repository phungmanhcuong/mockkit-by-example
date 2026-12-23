"""Chains: A does something, which starts B, which starts C. Only A is called by the test.

    A  api       POST /orders           -> order NEW, message in the queue `ship`
    B  worker    from the queue         -> label bought, order SHIPPED
    C  announce  from the table stream  -> OrderShipped on the event bus
    D  invoice   from a rule of the bus -> invoices/ID.json in the bucket
    E  mail      from the bucket        -> mail to the bookkeeping

moto keeps the table, queue, bus and bucket. `story.on` says which function listens where, as terraform/ does.
Every function runs with its own role: with one for all, a permission that one lacks could come from another.
"""

import json
from pathlib import Path

import pytest
import roles
from mockkit import sources
from mockkit.story import feature

from orders import announce, api, invoice, mail, worker

SHIPPED = json.loads((Path(__file__).parents[1] / "terraform/events/order-shipped.json").read_text())
CHAIN = {
    "policy": roles.policy("api"),  # for A, which the tests call; B to E bring their own
    "moto": ["events"],
}
ASYNCHRONOUS = {"retries": 2, "on_failure": "failures", "timeout": 30}
pytestmark = [
    feature("From the order to the invoice"),
    pytest.mark.mockkit("mocks/chain/world.json", **CHAIN),
]


@pytest.fixture
def chain(story, chain_to_d):
    """A to E."""
    mails(story, roles.policy("mail"))
    return story


def mails(story, role):
    options = {"function_name": "mail", "policy": role, **ASYNCHRONOUS}
    story.on("s3:documents", "E: the invoice is mailed", mail.handler, **options)


@pytest.fixture
def chain_to_d(story, mockkit):
    """A to D, for orders that get no invoice: a function that waits for nothing would fail the test.
    The numbers are those of terraform/main.tf and terraform/chain.tf."""
    mockkit.rule("shipped", SHIPPED, "lambda:invoice", bus="orders")
    story.on(
        "ship",
        "B: the worker ships the order",
        worker.handler,
        policy=roles.policy("worker"),
        batch_size=5,
        report_batch_item_failures=True,
        visibility_timeout=540,
        timeout=90,
    )
    story.on(
        "dynamodb:orders",
        "C: the change is announced",
        announce.handler,
        policy=roles.policy("announce"),
        batch_size=10,
        report_batch_item_failures=True,
        bisect_on_error=True,
        retries=5,
        on_failure="failures",
    )
    story.on(
        "events:orders",
        "D: the invoice is written",
        invoice.handler,
        function_name="invoice",
        policy=roles.policy("invoice"),
        **ASYNCHRONOUS,
    )
    return story


def order(sku="kettle", qty=2, key="k-1"):
    return sources.http_api(
        "POST",
        "/orders",
        json={"sku": sku, "qty": qty},
        route="POST /orders",
        headers={"idempotency-key": key},
    )


def look_up(mockkit, order_id):
    event = sources.http_api("GET", f"/orders/{order_id}", route="GET /orders/{id}")
    return mockkit.invoke(api.handler, event).json()


def documents():
    """Every object of the bucket, read back from moto."""
    import boto3

    s3 = boto3.client("s3")
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="documents").get("Contents", [])]
    return {k: json.loads(s3.get_object(Bucket="documents", Key=k)["Body"].read()) for k in keys}


# --- the smallest chain


@pytest.mark.mockkit(weather="calm")
def test_a_starts_b_starts_c(story, mockkit):
    """A -> B -> C: an order, its shipping, the news about it."""
    story.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    mockkit.rule("everything", {"source": ["orders"]}, "lambda:listener", bus="orders")
    news = []
    batch = {"report_batch_item_failures": True}
    b, c = roles.policy("worker"), roles.policy("announce")
    story.on("ship", "B: the worker ships the order", worker.handler, policy=b, **batch)
    story.on("dynamodb:orders", "C: the change is announced", announce.handler, policy=c, **batch)
    story.on(
        "events:orders", "a listener", lambda event, context: news.append(event), function_name="listener"
    )
    created = story.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    with story.then("the news names her order and its label"):
        (event,) = news
        assert event["detail-type"] == "OrderShipped"
        assert event["detail"] == {
            "id": created.value.json()["id"],
            "sku": "kettle",
            "qty": 2,
            "label": "L-77",
        }


# --- the whole chain


@pytest.mark.parametrize("delivery", ["after", "at_once", "twice"])
def test_one_order_runs_through_all_five_links(chain, mockkit, delivery):
    """However the messages arrive: one label, one invoice, one mail."""
    chain.delivery = delivery
    chain.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    chain.given("the bookkeeping can be mailed", stub="chain/mail_L77")
    created = chain.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    order_id = created.value.json()["id"]
    with chain.then("Ann sees her label"):
        assert look_up(mockkit, order_id)["label"] == "L-77"
    with chain.then("there is one invoice over 2 x 42.00"):
        assert documents() == {
            f"invoices/{order_id}.json": {
                "order_id": order_id,
                "label": "L-77",
                "sku": "kettle",
                "qty": 2,
                "total_cents": 8400,
            }
        }
    with chain.then("the carrier was asked once and one mail was sent"):
        mockkit.verify("POST /v1/labels")
        mockkit.verify("sesv2.SendEmail")


@pytest.mark.mockkit(weather="calm")  # it counts calls, and bad weather repeats some
def test_the_links_run_in_this_order(chain, mockkit):
    """`in_order` looks at AWS and web calls together, whichever function made them."""
    chain.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    chain.given("the bookkeeping can be mailed", stub="chain/mail_L77")
    chain.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    with chain.then("every link used what the one before it left"):
        mockkit.in_order(
            "dynamodb.PutItem",  # A
            "sqs.SendMessage",
            "POST /v1/labels",  # B
            "events.PutEvents",  # C
            "s3.PutObject",  # D
            "s3.GetObject",  # E
            "sesv2.SendEmail",
        )


def test_two_orders_do_not_mix(chain, mockkit):
    """The same functions run for both; `remember` in the stubs ties each label to its own order."""
    chain.given("the carrier numbers its labels by order", stub="chain/carrier_labels_by_order")
    chain.given("the bookkeeping can be mailed", stub="chain/mail_any")
    ann = chain.when("Ann orders 2 kettles", mockkit.invoke, api.handler, order("kettle", 2, "ann"))
    bob = chain.when("Bob orders 3 teapots", mockkit.invoke, api.handler, order("teapot", 3, "bob"))
    with chain.then("each invoice has its own label and price"):
        ids = [r.value.json()["id"] for r in (ann, bob)]
        found = documents()
        assert [found[f"invoices/{i}.json"]["label"] for i in ids] == [f"L-{i}" for i in ids]
        assert [found[f"invoices/{i}.json"]["total_cents"] for i in ids] == [8400, 5700]


# --- where a chain stops


def test_a_refused_order_goes_no_further_than_the_news(chain_to_d, mockkit):
    """A -> B -> C, and the rule lets no OrderRejected through to D."""
    chain_to_d.given("the carrier refuses kettles", stub="chain/carrier_refuses")
    created = chain_to_d.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    with chain_to_d.then("Ann reads why"):
        assert look_up(mockkit, created.value.json()["id"])["reason"] == "no kettles by air"
    with chain_to_d.then("the news was sent, and no function is subscribed to it"):
        (dropped,) = chain_to_d.dropped("events:orders")
        assert json.loads(dropped)["reason"] == "no kettles by air"
    with chain_to_d.then("there is no invoice"):
        assert documents() == {}


def test_a_link_that_keeps_failing_leaves_a_note(chain_to_d, mockkit):
    """D has no price for the garden gnome: three tries, then the event waits in `failures`."""
    chain_to_d.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    created = chain_to_d.when("A: Ann orders a gnome", mockkit.invoke, api.handler, order("gnome", 1))
    with chain_to_d.then("the note has the event, the error and the number of tries"):
        (note,) = map(json.loads, chain_to_d.dead_letters("failures"))
        assert note["requestContext"]["approximateInvokeCount"] == 3
        assert note["requestPayload"]["detail"]["id"] == created.value.json()["id"]
        assert note["responsePayload"]["errorMessage"] == "no price for gnome"
    with chain_to_d.then("the order itself is shipped, only its invoice is missing"):
        assert look_up(mockkit, created.value.json()["id"])["status"] == "SHIPPED"
        assert documents() == {}


@pytest.mark.mockkit(
    deny=[{"action": "s3:PutObject", "resource": "arn:aws:s3:::documents/invoices/*"}], **CHAIN
)
def test_a_link_whose_role_misses_a_permission(chain_to_d, mockkit):
    """D may not write to the bucket. A, B and C are done, and the note in `failures` names the permission."""
    chain_to_d.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    created = chain_to_d.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    with chain_to_d.then("her order is shipped"):
        assert look_up(mockkit, created.value.json()["id"])["status"] == "SHIPPED"
    with chain_to_d.then("the note says what the role of D lacks"):
        (note,) = map(json.loads, chain_to_d.dead_letters("failures"))
        assert "not authorized to perform: s3:PutObject" in note["responsePayload"]["errorMessage"]
        assert documents() == {}


def test_a_link_cannot_borrow_a_permission(chain_to_d, mockkit):
    """E lacks `UpdateItem`, B has it. With one role for all, nobody would notice before AWS does."""
    mails(chain_to_d, roles.change(roles.policy("mail"), "dynamodb:UpdateItem"))
    chain_to_d.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    chain_to_d.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    with chain_to_d.then("the note names the role and what it lacks"):
        (note,) = map(json.loads, chain_to_d.dead_letters("failures"))
        error = note["responsePayload"]["errorMessage"]
        assert "mockkit-role/mail is not authorized to perform: dynamodb:UpdateItem" in error


def test_a_link_that_fails_once_does_not_break_the_chain(chain, mockkit):
    """B gets a 503. Nine minutes later the message is visible again, and B, C, D and E run."""
    chain.given("the carrier is down, then sells label L-77", stub="chain/carrier_down_once")
    chain.given("the bookkeeping can be mailed", stub="chain/mail_L77")
    created = chain.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    order_id = created.value.json()["id"]
    with chain.then("the order still waits"):
        assert look_up(mockkit, order_id)["status"] == "NEW"
        assert documents() == {}
    chain.when("nine minutes pass", mockkit.clock.advance, minutes=9)
    with chain.then("the invoice is there"):
        assert list(documents()) == [f"invoices/{order_id}.json"]


def test_the_last_link_tries_again_and_mails_once(chain, mockkit):
    """SES refuses the first mail. E gives its claim back, so the second try can mail."""
    chain.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    chain.given("SES refuses once, then takes the mail", stub="chain/mail_refused_once")
    chain.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    with chain.then("the second try was the last"):
        mockkit.verify("sesv2.SendEmail", times=2)
        assert chain.dead_letters("failures") == []


# --- between two links


def test_step_by_step(chain, mockkit):
    """With "manual" nothing moves until the test says so: look at the world between the links."""
    chain.delivery = "manual"
    chain.given("the carrier sells label L-77", stub="chain/carrier_sells_L77")
    chain.given("the bookkeeping can be mailed", stub="chain/mail_L77")
    created = chain.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    order_id = created.value.json()["id"]
    chain.deliver("dynamodb:orders")  # the new order is on the stream too; C has nothing to say about it
    with chain.then("after A the order is NEW"):
        assert look_up(mockkit, order_id)["status"] == "NEW"
        mockkit.verify("events.PutEvents", times=0)
    chain.deliver("ship")
    with chain.then("after B it is SHIPPED, and nobody knows yet"):
        assert look_up(mockkit, order_id)["status"] == "SHIPPED"
        mockkit.verify("events.PutEvents", times=0)
    chain.deliver("dynamodb:orders")
    with chain.then("after C the news is out, without an invoice"):
        mockkit.verify("events.PutEvents")
        assert documents() == {}
    chain.deliver("events:orders")
    with chain.then("after D there is an invoice, and no mail"):
        assert list(documents()) == [f"invoices/{order_id}.json"]
        mockkit.verify("sesv2.SendEmail", times=0)
    chain.deliver("s3:documents")
    with chain.then("after E the bookkeeping has it"):
        mockkit.verify("sesv2.SendEmail")
    chain.deliver("dynamodb:orders")  # E's mark on the order is a change as well; C stays silent
    with chain.then("there was no second news"):
        mockkit.verify("events.PutEvents")


@pytest.mark.parametrize(
    "seed",
    [pytest.param(n, marks=pytest.mark.mockkit(weather="rough", seed=n, **CHAIN)) for n in range(1, 9)],
)
def test_the_chain_in_bad_weather(chain, mockkit, seed):
    """Messages twice and out of order, throttled calls, stale reads: the end is the same."""
    chain.given("the carrier numbers its labels by order", stub="chain/carrier_labels_by_order")
    chain.given("the bookkeeping can be mailed", stub="chain/mail_any")
    created = chain.when("A: Ann orders 2 kettles", mockkit.invoke, api.handler, order())
    order_id = created.value.json()["id"]
    with chain.then("one invoice, one mail"):
        assert [d["total_cents"] for d in documents().values()] == [8400]
        mockkit.verify("sesv2.SendEmail")
        assert look_up(mockkit, order_id)["status"] == "SHIPPED"
    with chain.then("the weather really was bad"):
        assert mockkit.weather.seed == seed
        assert mockkit.weather.applied
