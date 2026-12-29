"""A: opening a claim, the upload link, and the approval by a person."""

import json
from urllib.parse import parse_qs, urlsplit

import boto3
import pytest
import returns_roles
from mockkit import sources
from returns_world import ID

from returns import claims as api

pytestmark = pytest.mark.mockkit("mocks/world.json", policy=returns_roles.policy("claims"))
NEW, NO_INVOICE = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


def ask(mockkit, body=None, **more):
    event = sources.http_api(
        "POST", "/returns", json=body, route="POST /returns", clock=mockkit.clock, **more
    )
    return mockkit.invoke(api.handler, event)


def approve(mockkit, claim_id=ID):
    route = "POST /returns/{id}/approval"
    event = sources.http_api("POST", f"/returns/{claim_id}/approval", route=route, clock=mockkit.clock)
    return mockkit.invoke(api.handler, event)


def test_a_claim_remembers_what_was_bought(mockkit, claims):
    """Price and pieces come from the invoice, never from the customer."""
    answer = ask(mockkit, {"order_id": ID, "qty": 1, "total_cents": 999999})
    assert answer.status == 201
    saved = claims()
    assert (saved["status"], saved["sku"], saved["qty"]) == ("OPEN", "kettle", 1)
    assert (saved["bought_qty"], saved["total_cents"], saved["attempt"]) == (2, 8400, 0)
    assert 0 <= saved["claimed_at"] - saved["bought_at"] < 60


def test_the_link_is_for_one_file_and_fifteen_minutes(mockkit):
    link = urlsplit(ask(mockkit, {"order_id": ID, "qty": 1}).json()["upload"])
    query = parse_qs(link.query)
    assert link.path.endswith(f"/receipts/{ID}.pdf")
    assert query["X-Amz-Expires"] == ["900"]
    assert query["X-Amz-SignedHeaders"] == ["content-type;host"]  # another type of file does not fit


@pytest.mark.parametrize(
    ("body", "status", "error"),
    [
        (None, 400, "JSON object"),
        ([1], 400, "JSON object"),
        ({"qty": 1}, 400, "order_id"),
        ({"order_id": "../x", "qty": 1}, 400, "order_id"),
        ({"order_id": ID, "qty": 0}, 400, "qty"),
        ({"order_id": ID, "qty": True}, 400, "qty"),
        ({"order_id": ID.replace("0", "1"), "qty": 1}, 404, "no such order"),
        ({"order_id": NEW, "qty": 1}, 409, "not shipped"),
        ({"order_id": NO_INVOICE, "qty": 1}, 409, "invoice"),
    ],
)
def test_a_claim_that_cannot_be_opened(mockkit, body, status, error):
    answer = ask(mockkit, body)
    assert answer.status == status
    assert error in answer.json()["error"]
    assert boto3.client("dynamodb").scan(TableName="claims")["Count"] == 0


def test_asking_again_gives_a_new_link_and_no_second_claim(mockkit):
    body = {"order_id": ID, "qty": 1}
    assert [ask(mockkit, body).status, ask(mockkit, body).status] == [201, 200]
    assert ask(mockkit, {**body, "qty": 2}).status == 409


def test_an_order_is_not_returned_twice(mockkit, claims):
    claims(status="CLOSED")
    assert ask(mockkit, {"order_id": ID, "qty": 1}).status == 409


# --- the approval


def test_a_person_approves_and_the_refund_starts(mockkit, claims, machine):
    claims(status="REVIEW", refund_cents=4200, reasons=["hard to read"])
    assert approve(mockkit).status == 200
    (execution,) = machine.executions.values()
    assert execution.input["refund_cents"] == 4200
    assert execution.name == f"{ID}.1"


def test_a_second_click_starts_nothing_new(mockkit, claims, machine):
    claims(status="REVIEW", refund_cents=4200, reasons=[])
    assert [approve(mockkit).status, approve(mockkit).status] == [200, 200]
    assert list(machine.executions) == [f"{ID}.1"]
    assert claims()["attempt"] == 1


@pytest.mark.parametrize(("status", "answer"), [("CLOSED", 409), ("REJECTED", 409), (None, 404)])
def test_nothing_else_can_be_approved(mockkit, claims, status, answer):
    if status:
        claims(status=status, refund_cents=1)
    assert approve(mockkit).status == answer


def test_a_start_that_failed_is_repaired_by_the_next_click(mockkit, claims):
    """The claim is approved, then Step Functions is down. The next click starts what the first could not."""
    claims(status="REVIEW", refund_cents=4200, reasons=[])
    mockkit.stub("stepfunctions.StartExecution", error="StateMachineDoesNotExist", times=1)
    execution = "arn:aws:states:us-east-1:123456789012:execution:refund:x"
    answer = {"executionArn": execution, "startDate": "2026-12-23T00:00:00Z"}
    mockkit.stub("stepfunctions.StartExecution", response=answer, times=1)
    with pytest.raises(Exception, match="StateMachineDoesNotExist"):
        approve(mockkit)
    assert claims()["status"] == "APPROVED"
    assert approve(mockkit).status == 200
    started = mockkit.verify("stepfunctions.StartExecution", times=2)
    assert {json.loads(c.request["input"])["reference"] for c in started} == {f"{ID}.1"}
