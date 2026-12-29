"""One AWS service at a time: Textract, SNS, STS, Kinesis, DynamoDB transactions."""

import json

import boto3
import pytest
import returns_roles
from botocore.exceptions import ClientError
from mockkit import sources
from returns_world import ID, cancelled

from returns import decide, figures, partner, restock, scan, tell

WORLD = "mocks/world.json"


def as_role(name, *files):
    return pytest.mark.mockkit(*files, WORLD, policy=returns_roles.policy(name))


# --- Textract


def upload(key=f"receipts/{ID}.pdf", tag="v1"):
    event = sources.s3("ObjectCreated:Put", "receipts", key)
    event["Records"][0]["s3"]["object"]["eTag"] = tag
    return event


@as_role("scan")
def test_the_same_upload_twice_is_one_job(mockkit, textract):
    """The token is made from the key and the file's hash: another file under the same key is another job."""
    for tag in ("v1", "v1", "v2"):
        mockkit.invoke(scan.handler, upload(tag=tag))
    assert len(textract.jobs) == 2
    for job in textract.jobs.values():
        assert job["JobTag"] == ID
        assert job["DocumentLocation"]["S3Object"]["Name"] == f"receipts/{ID}.pdf"


@as_role("scan")
def test_too_many_jobs_are_tried_again_by_lambda(mockkit):
    """The error leaves the function, so Lambda's own retries bring the event back."""
    mockkit.stub("textract.StartDocumentTextDetection", error="LimitExceededException")
    with pytest.raises(ClientError, match="LimitExceededException"):
        mockkit.invoke(scan.handler, upload())


def finished(status="SUCCEEDED", claim_id=ID):
    message = json.dumps({"JobId": "job-1", "Status": status, "JobTag": claim_id})
    return {"Records": [{"EventSource": "aws:sns", "Sns": {"Message": message}}]}


@as_role("decide")
def test_a_text_of_several_pages_is_read_to_the_end(mockkit, claims, textract, machine):
    """The total stands on the third page. Without it the receipt would look doubtful."""
    claims(status="OPEN")
    filler = [(f"line {n}", 99.0) for n in range(5)]
    textract.lines = [(f"Order: {ID}", 99.0), *filler, ("Total: 84.00", 99.0)]
    mockkit.invoke(decide.handler, finished())
    pages = mockkit.verify("textract.GetDocumentTextDetection", times=3)
    assert [p.request.get("NextToken") for p in pages] == [None, "3", "6"]
    assert claims()["status"] == "APPROVED"


@pytest.mark.parametrize("status", ["FAILED", "PARTIAL_SUCCESS", "ERROR"])
@as_role("decide")
def test_a_job_that_did_not_succeed_is_no_receipt(mockkit, claims, status):
    """A part of a receipt is not trusted either. The text is not even fetched."""
    claims(status="OPEN")
    mockkit.invoke(decide.handler, finished(status))
    assert (claims()["status"], claims()["reasons"]) == ("REVIEW", ["the receipt cannot be read"])


@as_role("decide")
def test_a_message_for_a_claim_that_is_not_there_is_an_error(mockkit):
    with pytest.raises(LookupError, match="no claim"):
        mockkit.invoke(decide.handler, finished())


@as_role("decide")
def test_a_decision_that_stopped_halfway_is_finished_by_the_next_delivery(mockkit, claims, machine):
    """Approved, but the workflow never started. The message comes again: one decision, one workflow."""
    claims(status="APPROVED", attempt=1, refund_cents=4200, reasons=[])
    mockkit.invoke(decide.handler, finished())
    assert list(machine.executions) == [f"{ID}.1"]
    mockkit.verify("textract.GetDocumentTextDetection", times=0)


# --- SNS: who hears what


@pytest.mark.parametrize(
    ("kind", "hears"),
    [
        ("closed", ["mail", "partner"]),
        ("rejected", ["mail"]),
        ("review", ["staff"]),
        ("stuck", ["staff"]),
        ("late", ["staff"]),
    ],
)
@as_role("tell", "mocks/listeners.json")
def test_each_kind_of_news_reaches_the_right_ears(story, mockkit, kind, hears):
    """The filters are those of terraform/events/return-news.json."""
    heard = []

    def listen(name):
        return lambda event, context: heard.append(name)

    if "mail" in hears:
        story.on("sns:news", "the bookkeeping is mailed", listen("mail"), function_name="mail")
    for queue in {"partner", "staff"} & set(hears):
        story.on(queue, f"{queue} hears it", listen(queue))
    claim = {"id": ID, "sku": "kettle", "qty": 1, "refund_cents": 4200, "reference": f"{ID}.1"}
    story.when(f"news: {kind}", mockkit.invoke, tell.handler, {"kind": kind, "claim": claim})
    with story.then("nobody else hears it"):
        assert sorted(set(heard)) == hears  # SNS may deliver twice


# --- STS: a bucket in another account


def handed_over(mockkit, *ids, qty=1):
    news = [json.dumps({"kind": "closed", "id": i, "sku": "kettle", "qty": qty}) for i in ids]
    records = [{"messageId": f"m-{n}", "eventSource": "aws:sqs", "body": b} for n, b in enumerate(news)]
    return mockkit.invoke(partner.handler, {"Records": records})["batchItemFailures"]


@as_role("partner")
def test_the_partners_role_is_taken_once_for_many_returns(mockkit, partner_role):
    assert handed_over(mockkit, "a", "b") == handed_over(mockkit, "c") == []
    assert partner_role["count"] == 1
    keys = [o["Key"] for o in boto3.client("s3").list_objects_v2(Bucket="partner")["Contents"]]
    assert keys == ["incoming/a.json", "incoming/b.json", "incoming/c.json"]


@as_role("partner")
def test_credentials_that_end_soon_are_replaced(mockkit, partner_role):
    """Four minutes are left: too few to start with."""
    partner_role["minutes"] = 4
    handed_over(mockkit, "a")
    handed_over(mockkit, "b")
    assert partner_role["count"] == 2


@as_role("partner")
def test_a_session_that_ended_early_is_replaced_at_once(mockkit, partner_role):
    """By the clock it is still valid, but the partner has revoked it. The message need not come again."""
    ended = {"code": "ExpiredToken", "message": "The provided token has expired.", "unmodeled": True}
    mockkit.stub("s3.PutObject", error=ended, times=5)  # boto3 tries five times by itself
    assert handed_over(mockkit, "a") == []
    assert partner_role["count"] == 2


@as_role("partner")
def test_when_the_partner_takes_the_role_away_the_messages_wait(mockkit):
    mockkit.stub("sts.AssumeRole", error={"code": "AccessDenied", "status": 403, "unmodeled": True})
    assert handed_over(mockkit, "a", "b") == [{"itemIdentifier": "m-0"}, {"itemIdentifier": "m-1"}]


# --- Kinesis


def returned(n, sku="kettle", qty=1):
    return {"reference": f"r-{n}", "sku": sku, "qty": qty}


def count(mockkit, *records):
    event = sources.kinesis("returns", *records)
    numbers = [r["kinesis"]["sequenceNumber"] for r in event["Records"]]
    failed = mockkit.invoke(figures.handler, event)["batchItemFailures"]
    return [numbers.index(f["itemIdentifier"]) for f in failed]


def pieces(sku):
    item = boto3.resource("dynamodb").Table("figures").get_item(Key={"pk": f"sku#{sku}"}).get("Item", {})
    return item.get("pieces", 0), item.get("claims", 0)


@as_role("figures")
def test_pieces_are_added_up_by_product(mockkit):
    assert count(mockkit, returned(1, qty=2), returned(2, "sofa"), returned(3)) == []
    assert (pieces("kettle"), pieces("sofa")) == ((3, 2), (1, 1))


@as_role("figures")
def test_a_record_that_comes_again_counts_once(mockkit):
    """Also when it comes in another batch, or twice in one."""
    count(mockkit, returned(1), returned(2))
    count(mockkit, returned(2), returned(3), returned(3))
    assert pieces("kettle") == (3, 3)


@pytest.mark.parametrize(
    "bad",
    [{"sku": "kettle"}, ["kettle"], "kettle", {**returned(9), "qty": "many"}],
    ids=["short", "list", "text", "qty"],
)
@as_role("figures")
def test_a_bad_record_is_left_out(mockkit, caplog, bad):
    """It would fail each time, and Lambda would give up on it together with the good ones behind it."""
    assert count(mockkit, returned(1), bad, returned(3)) == []
    assert pieces("kettle") == (2, 2)
    assert "is left out" in caplog.text


@as_role("figures")
def test_when_dynamodb_refuses_the_batch_stops_there(mockkit):
    """This may pass. What came before it is counted; it and all behind it come again, in their order."""
    mockkit.stub("dynamodb.TransactWriteItems", error=cancelled("None", "TransactionConflict"), times=1)
    batch = [returned(1), returned(2), returned(3)]
    assert count(mockkit, *batch) == [0]
    assert count(mockkit, *batch) == []
    assert pieces("kettle") == (3, 3)


@pytest.mark.mockkit(WORLD)
def test_the_stream_goes_on_behind_a_bad_record(story, mockkit):
    """With the settings of Terraform."""
    story.on(
        "kinesis:returns",
        "the figures are updated",
        figures.handler,
        batch_size=100,
        retries=5,
        bisect_on_error=True,
        report_batch_item_failures=True,
        on_failure="failures",
    )

    def send(*records):
        for record in records:
            boto3.client("kinesis").put_record(
                StreamName="returns", PartitionKey="kettle", Data=json.dumps(record).encode()
            )

    story.when("three records come, the second is broken", send, returned(1), {"sku": "x"}, returned(3))
    with story.then("the good ones are counted, and Lambda gave up on nothing"):
        assert pieces("kettle") == (2, 2)
        assert story.dead_letters("failures") == []


# --- a DynamoDB transaction


JOB = {"id": ID, "attempt": 1, "sku": "kettle", "qty": 2, "reference": f"{ID}.1"}


def stock():
    return boto3.resource("dynamodb").Table("stock").get_item(Key={"pk": "kettle"})["Item"]["pieces"]


@as_role("restock")
def test_stock_and_claim_change_together(mockkit, claims):
    claims(status="REFUNDING", attempt=1)
    mockkit.invoke(restock.handler, JOB)
    assert (stock(), claims()["status"]) == (7, "CLOSED")


@pytest.mark.parametrize(
    ("claim", "sku", "why"),
    [
        ({"status": "REVIEW", "attempt": 1}, "kettle", "claim: ConditionalCheckFailed"),
        ({"status": "REFUNDING", "attempt": 2}, "kettle", "claim: ConditionalCheckFailed"),
        ({"status": "CLOSED", "attempt": 2}, "kettle", "claim: ConditionalCheckFailed"),
        ({"status": "REFUNDING", "attempt": 1}, "teapot", "stock: ConditionalCheckFailed"),
    ],
    ids=["reopened", "newer-attempt", "closed-by-another-attempt", "unknown-product"],
)
@as_role("restock")
def test_if_one_half_fails_the_other_is_not_written(mockkit, claims, claim, sku, why):
    before = claims(**claim)
    with pytest.raises(restock.CannotRestock, match=why):
        mockkit.invoke(restock.handler, {**JOB, "sku": sku})
    assert (stock(), claims()) == (5, before)


@as_role("restock")
def test_an_answer_that_was_lost_does_not_count_twice(mockkit, claims):
    """boto3 sends the same request again after an error on AWS's side, with the same token."""
    mockkit.stub("dynamodb.TransactWriteItems", error={"code": "InternalServerError", "status": 500}, times=1)
    claims(status="REFUNDING", attempt=1)
    mockkit.invoke(restock.handler, JOB)
    tries = mockkit.verify("dynamodb.TransactWriteItems", times=2)
    assert len({t.request["ClientRequestToken"] for t in tries}) == 1
    assert len(tries[0].request["ClientRequestToken"]) <= 36
    assert stock() == 7
