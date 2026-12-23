"""The whole return, from the customer's request to the partner and the figures.

The test plays whoever is outside: the customer, Textract's reading, the provider, the person who approves.

    A claims -> upload -> B scan -> Textract -> C decide -> workflow (D refund, wait, F restock, H tell)
    provider -> E webhook -> the workflow goes on -> H mail, I partner, J figures
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import boto3
import pytest
import returns_roles
from atomic import one_write_at_a_time
from conftest import ID
from mockkit import sources
from mockkit.story import feature

from returns import claims as api
from returns import decide, figures, mail, partner, scan

ALL = (
    "claims",
    "scan",
    "decide",
    "refund",
    "webhook",
    "restock",
    "undo",
    "tell",
    "mail",
    "partner",
    "figures",
)
WORLD = {"policy": returns_roles.policy(*ALL, textract=True)}
pytestmark = [
    feature("Returning goods"),
    pytest.mark.mockkit("mocks/world.json", "mocks/listeners.json", **WORLD),
]
SOFA = "910c4064-c533-5218-82fa-751fa84359c6"
PENDING = {"status": 201, "json": {"status": "pending"}}


@pytest.fixture
def until_decided(story):
    """B and C, as in Terraform."""
    retries = {"retries": 2, "on_failure": "failures"}
    story.on("s3:receipts", "B: the receipt is scanned", scan.handler, function_name="scan", **retries)
    story.on("sns:texts", "C: the claim is decided", decide.handler, function_name="decide", **retries)
    return story


@pytest.fixture
def whole(until_decided):
    """And everything after the workflow."""
    story = until_decided
    story.on("sns:news", "H: a mail is sent", mail.handler, function_name="mail", retries=2)
    story.on(
        "partner",
        "I: the partner gets a copy",
        partner.handler,
        batch_size=5,
        report_batch_item_failures=True,
    )
    story.on(
        "kinesis:returns",
        "J: the figures change",
        figures.handler,
        report_batch_item_failures=True,
        retries=5,
    )
    return story


def claim(mockkit, order_id=ID, qty=1):
    body = {"order_id": order_id, "qty": qty}
    event = sources.http_api("POST", "/returns", json=body, route="POST /returns", clock=mockkit.clock)
    return mockkit.invoke(api.handler, event)


def upload(order_id=ID):
    """What the customer's browser does with the link."""
    boto3.client("s3").put_object(Bucket="receipts", Key=f"receipts/{order_id}.pdf", Body=b"%PDF")


def item(table, key, name="pk"):
    return boto3.resource("dynamodb").Table(table).get_item(Key={name: key}).get("Item", {})


def files(bucket):
    s3 = boto3.client("s3")
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    return {k: json.loads(s3.get_object(Bucket=bucket, Key=k)["Body"].read()) for k in keys}


# --- the good way


def go_through(story, mockkit, textract, machine, refunds, provider_calls):
    refunds(PENDING)
    story.when("Ann wants to return one of two kettles", claim, mockkit)
    story.when("she uploads the receipt", upload)
    story.when("Textract has read it", textract.done)
    story.when("the workflow runs", machine.run)
    story.when("the provider has paid", provider_calls, "paid")
    story.when("the workflow goes on", machine.run)


def check_the_end(mockkit, claims):
    assert claims()["status"] == "CLOSED"
    assert item("stock", "kettle")["pieces"] == 6
    assert item("figures", "sku#kettle")["pieces"] == 1
    assert files("partner") == {f"incoming/{ID}.json": {"return": ID, "sku": "kettle", "qty": 1}}
    mockkit.verify("POST /v1/refunds")


@pytest.mark.parametrize("delivery", ["after", "at_once", "twice"])
def test_a_return_from_the_claim_to_the_figures(
    whole, mockkit, textract, machine, refunds, provider_calls, partner_role, claims, delivery
):
    """However the messages arrive: one refund, one piece in the stock, one file at the partner."""
    whole.delivery = delivery
    go_through(whole, mockkit, textract, machine, refunds, provider_calls)
    with whole.then("money, stock, partner and figures agree"):
        check_the_end(mockkit, claims)
        (sent,) = {json.dumps(c.request["Content"]) for c in mockkit.calls if c.target == "sesv2.SendEmail"}
        assert "1 x kettle, 42.00 paid back" in sent


@pytest.mark.parametrize(
    "seed",
    [pytest.param(n, marks=pytest.mark.mockkit(weather="rough", seed=n, **WORLD)) for n in range(1, 9)],
)
def test_a_return_in_bad_weather(
    whole, mockkit, textract, machine, refunds, provider_calls, partner_role, claims, seed
):
    """Messages twice and out of order, throttled calls, stale reads."""
    go_through(whole, mockkit, textract, machine, refunds, provider_calls)
    with whole.then("the end is the same"):
        check_the_end(mockkit, claims)
        assert mockkit.weather.applied


@pytest.mark.mockkit(weather="calm", **WORLD)
def test_the_steps_inside_and_outside_aws_in_order(
    whole, mockkit, textract, machine, refunds, provider_calls, partner_role
):
    textract.lines = textract.lines[1:3]  # one page
    go_through(whole, mockkit, textract, machine, refunds, provider_calls)
    with whole.then("each step used what the one before it left"):
        (restocked,) = mockkit.verify(
            "dynamodb.TransactWriteItems", match={"ClientRequestToken": {"$exists": True}}
        )
        mockkit.in_order(
            "textract.StartDocumentTextDetection",
            "textract.GetDocumentTextDetection",
            "stepfunctions.StartExecution",
            "secretsmanager.GetSecretValue",
            "POST /v1/refunds",
            "kms.VerifyMac",
            "stepfunctions.SendTaskSuccess",
            restocked,
            "kinesis.PutRecord",
            "sts.AssumeRole",
        )


# --- the other ways


def test_a_claim_for_too_many_pieces_ends_with_a_mail(until_decided, mockkit, textract, machine, claims):
    story = until_decided
    story.on("sns:news", "H: a mail is sent", mail.handler, function_name="mail", retries=2)
    story.when("Ann wants to return three of two kettles", claim, mockkit, ID, 3)
    story.when("she uploads the receipt", upload)
    story.when("Textract has read it", textract.done)
    with story.then("no money moves, and the mail says why"):
        assert (claims()["status"], machine.executions) == ("REJECTED", {})
        (sent, *_) = [c.request for c in mockkit.calls if c.target == "sesv2.SendEmail"]
        assert "more pieces than were bought" in json.dumps(sent)


def test_a_blurred_receipt_waits_for_a_person(
    until_decided, mockkit, textract, machine, refunds, provider_calls, claims
):
    """The staff is told, somebody approves, and then the money goes back."""
    story, staff = until_decided, []
    story.on(
        "staff",
        "a person looks",
        lambda event, context: staff.append(json.loads(event["Records"][0]["body"])),
    )
    textract.lines[1] = (f"Order: {ID}", 61.0)
    story.when("Ann wants to return a kettle", claim, mockkit)
    story.when("she uploads a blurred receipt", upload)
    story.when("Textract has read it", textract.done)
    with story.then("the staff knows the reason, and nothing has started"):
        assert staff[0]["reasons"] == ["the receipt is hard to read"]
        assert machine.executions == {}
    refunds({"status": 200, "json": {"status": "declined"}})
    route = "POST /returns/{id}/approval"
    event = sources.http_api("POST", f"/returns/{ID}/approval", route=route, clock=mockkit.clock)
    story.when("Bob approves", mockkit.invoke, api.handler, event)
    story.when("the workflow runs", machine.run)
    with story.then("the provider declined: the claim is with a person again"):
        assert (claims()["status"], staff[-1]["kind"]) == ("REVIEW", "review")


def test_a_sofa_is_too_expensive_to_go_through_alone(until_decided, mockkit, textract, claims):
    story, staff = until_decided, []
    story.on("staff", "a person looks", lambda event, context: staff.append(event))
    textract.lines = [(f"Order: {SOFA}", 99.0), ("Total: 999.00", 99.0)]
    story.when("Ann wants to return her sofa", claim, mockkit, SOFA)
    story.when("she uploads the receipt", upload, SOFA)
    story.when("Textract has read it", textract.done)
    with story.then("the receipt is fine, the amount is not"):
        assert claims(SOFA)["reasons"] == ["a large amount"]


def test_a_second_receipt_changes_nothing(until_decided, mockkit, textract, machine, claims):
    """Ann uploads again after the decision. The claim is not decided twice, and there is one workflow."""
    story = until_decided
    story.when("Ann wants to return a kettle", claim, mockkit)
    story.when("she uploads the receipt", upload)
    story.when("Textract has read it", textract.done)
    textract.lines = [("Total: 1.00", 99.0)]
    story.when("she uploads another file", upload)
    story.when("Textract has read that too", textract.done)
    with story.then("the first decision stands"):
        assert (claims()["status"], claims()["attempt"]) == ("APPROVED", 1)
        assert list(machine.executions) == [f"{ID}.1"]


def test_a_file_that_is_no_pdf_is_left_alone(mockkit, textract):
    """The bucket tells the function only of receipts/*.pdf. No consumer: nothing may be delivered."""
    boto3.client("s3").put_object(Bucket="receipts", Key="receipts/holiday.jpg", Body=b"")
    assert textract.jobs == {}


# --- at the same moment


@pytest.mark.mockkit(weather="calm", **WORLD)
def test_two_claims_for_one_order_at_the_same_moment(mockkit, claims, monkeypatch):
    """One piece and two pieces. One claim wins; the other customer is told."""
    lock, start = threading.Lock(), threading.Barrier(2)
    for name in ("client", "resource"):
        real = getattr(boto3, name)

        def one_by_one(*args, real=real, **kwargs):
            with lock:  # threads share boto3's session, which must not make two clients at once
                return real(*args, **kwargs)

        monkeypatch.setattr(boto3, name, one_by_one)

    def ask(n):
        start.wait(10)
        return claim(mockkit, ID, n + 1).status

    with mockkit.as_role(), one_write_at_a_time(), ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(ask, range(2)))
    assert sorted(answers) == [201, 409]
    assert claims()["qty"] == answers.index(201) + 1
