"""The refund workflow: terraform/workflows/refund.asl.json with the real functions, run by machine.py."""

import json

import boto3
import pytest
import returns_roles
from botocore.exceptions import ClientError
from returns_world import ID, cancelled

from returns import payment, restock, store

STEPS = ("refund", "restock", "undo", "tell", "webhook")
pytestmark = pytest.mark.mockkit("mocks/world.json", policy=returns_roles.policy("claims", *STEPS))
PENDING = {"status": 201, "json": {"status": "pending"}}
PAID = {"status": 200, "json": {"status": "paid"}}
CANCEL = f"/v1/refunds/{ID}.1/cancel"


def pieces(sku="kettle"):
    return boto3.resource("dynamodb").Table("stock").get_item(Key={"pk": sku})["Item"]["pieces"]


# --- the good way


def test_it_waits_for_the_provider_and_goes_on(machine, workflow, refunds, provider_calls, claims):
    refunds(PENDING)
    machine.run()
    assert (workflow.status, workflow.path) == ("RUNNING", ["Refund"])
    assert (claims()["status"], pieces()) == ("REFUNDING", 5)
    assert provider_calls("paid") == 204
    machine.run()
    assert workflow.path == ["Refund", "Paid?", "Restock", "Tell closed", "Closed"]
    assert (workflow.status, claims()["status"], pieces()) == ("SUCCEEDED", "CLOSED", 6)


def test_a_provider_that_pays_at_once_needs_no_call(machine, workflow, refunds, claims):
    refunds(PAID)
    machine.run()
    assert (workflow.status, claims()["status"]) == ("SUCCEEDED", "CLOSED")


def test_a_decline_gives_the_claim_to_a_person(machine, workflow, refunds, provider_calls, claims, staff):
    refunds(PENDING)
    machine.run()
    provider_calls("declined")
    machine.run()
    assert workflow.path[1:] == ["Paid?", "Reopen declined", "Tell review", "With a person"]
    assert (claims()["status"], claims()["reasons"]) == ("REVIEW", ["the payment provider declined"])
    assert (pieces(), [m["kind"] for m in staff()]) == (5, ["review"])


# --- the provider's call and our own steps cross


def test_the_result_comes_before_our_own_call_has_returned(
    mockkit, machine, workflow, provider_calls, refunds, claims, monkeypatch
):
    """The provider is so fast that it calls first. The token was saved before, so nothing is lost."""
    refunds(PENDING)
    real = payment.refund

    def slow(*args):
        result = real(*args)
        assert provider_calls("paid") == 204
        return result

    monkeypatch.setattr(payment, "refund", slow)
    machine.run()
    assert (workflow.status, claims()["status"]) == ("SUCCEEDED", "CLOSED")


def test_the_result_comes_between_two_tries(machine, workflow, refunds, provider_calls, claims, mockkit):
    """The first answer is lost, but the refund was made. The call comes when no try is running: its token
    is dead. The second try finds the result on the claim, and does not ask for money again."""
    refunds({"fault": "empty_response"})
    machine._step(workflow)  # the first try alone
    assert (workflow.waits, workflow.token) == ([5], None)
    assert provider_calls("paid") == 204
    machine.run()
    assert (workflow.status, claims()["status"]) == ("SUCCEEDED", "CLOSED")
    mockkit.verify("POST /v1/refunds")


def test_the_result_twice_and_then_the_opposite(machine, workflow, refunds, provider_calls, claims, staff):
    refunds(PENDING)
    machine.run()
    assert [provider_calls("paid"), provider_calls("paid"), provider_calls("declined")] == [204] * 3
    machine.run()
    assert (claims()["status"], pieces()) == ("CLOSED", 6)
    assert [m["kind"] for m in staff()] == ["late"]


# --- trying again


def test_the_provider_is_down_for_a_while(machine, workflow, refunds, mockkit):
    """5 s, 10 s, 20 s, as the workflow says. All tries are the same refund for the provider."""
    refunds({"status": 503}, {"status": 503}, {"fault": "connection_reset"}, PAID)
    machine.run()
    assert (workflow.status, workflow.waits) == ("SUCCEEDED", [5, 10, 20])
    calls = mockkit.verify("POST /v1/refunds", times=4)
    assert {c.request["headers"]["idempotency-key"] for c in calls} == {f"{ID}.1"}


def test_somebody_else_writes_the_stock(mockkit, machine, workflow, refunds):
    refunds(PAID)
    mockkit.stub("dynamodb.TransactWriteItems", error=cancelled("TransactionConflict", "None"), times=2)
    machine.run()
    assert (workflow.status, workflow.waits, pieces()) == ("SUCCEEDED", [1, 2], 6)


def test_a_restock_whose_answer_was_lost_counts_once(mockkit, machine, workflow, refunds, claims):
    """The transaction went through, but its answer was lost. The step runs again: all is done."""
    refunds(PAID)
    machine.run()
    assert pieces() == 6
    mockkit.invoke(restock.handler, workflow.input)
    assert (pieces(), claims()["status"]) == (6, "CLOSED")


# --- undoing


def no_kettles():
    boto3.resource("dynamodb").Table("stock").delete_item(Key={"pk": "kettle"})


def test_a_failed_step_takes_back_what_was_done_in_reverse_order(machine, workflow, refunds, claims, mockkit):
    """The stock does not know the product: first the money, then the claim."""
    no_kettles()
    refunds(PAID)
    refunds({"status": 200}, path=CANCEL)
    machine.run()
    assert workflow.path[2:] == ["Restock", "Undo refund", "Reopen", "Tell review", "With a person"]
    mockkit.in_order("POST /v1/refunds", "dynamodb.TransactWriteItems", f"POST {CANCEL}", "sns.Publish")
    claim = claims()
    assert (claim["status"], claim["reasons"]) == ("REVIEW", ["a step failed"])
    assert not {"token", "refund"} & set(claim)  # a new attempt starts clean


def test_nobody_answers_for_three_days(machine, workflow, refunds, provider_calls, claims, staff):
    """The refund is cancelled. When the provider says "paid" after all, the staff hears of it."""
    refunds(PENDING)
    machine.run()
    refunds({"status": 200}, path=CANCEL)
    machine.timeout(workflow.name)
    assert workflow.path[1:] == ["Undo refund", "Reopen", "Tell review", "With a person"]
    assert workflow.data["problem"]["Error"] == "States.Timeout"
    assert provider_calls("paid") == 204
    assert claims()["status"] == "REVIEW"
    assert [m["kind"] for m in staff()] == ["review", "late"]


def test_the_undo_that_cannot_be_done_calls_for_help(machine, workflow, refunds, claims, staff):
    """The money is gone, the goods are not in the stock. Nobody can approve this claim again."""
    no_kettles()
    refunds(PAID)
    refunds({"status": 409}, path=CANCEL)
    machine.run()
    assert (workflow.status, workflow.error) == ("FAILED", "Stuck")
    assert claims()["status"] == "REFUNDING"
    assert staff() == [{"kind": "stuck", "id": ID, "reference": f"{ID}.1"}]


def test_the_undo_tries_again_too(machine, workflow, refunds):
    no_kettles()
    refunds(PAID)
    refunds({"status": 503}, {"status": 503}, {"status": 200}, path=CANCEL)
    machine.run()
    assert (workflow.status, workflow.waits) == ("SUCCEEDED", [5, 10])


def test_after_the_undo_a_new_attempt_is_a_new_refund(machine, workflow, refunds, claims, mockkit):
    """Same claim, new reference. With the old one the provider would answer with the cancelled refund."""
    refunds({"status": 422})
    machine.run()
    again = store.approve(ID, "REVIEW", {})
    store.start_refund(again)
    refunds(PAID)
    machine.run()
    assert claims()["status"] == "CLOSED"
    keys = [c.request["json"]["reference"] for c in mockkit.verify("POST /v1/refunds", times=2)]
    assert keys == [f"{ID}.1", f"{ID}.2"]


# --- starting


def test_an_old_workflow_does_not_pay_for_a_new_attempt(machine, workflow, claims, mockkit):
    claims(status="APPROVED", attempt=2, refund_cents=4200)
    machine.run()
    assert (workflow.status, workflow.error) == ("FAILED", "Outdated")
    assert (claims()["status"], claims()["attempt"]) == ("APPROVED", 2)
    mockkit.verify("POST /v1/refunds", times=0)


def test_the_same_start_twice_is_one_workflow(machine, workflow, refunds, approved):
    refunds(PAID)
    start = {
        "stateMachineArn": "arn:aws:states:us-east-1:123456789012:stateMachine:refund",
        "name": workflow.name,
        "input": json.dumps(approved),
    }
    states = boto3.client("stepfunctions")
    states.start_execution(**start)  # while it runs: the same answer again
    machine.run()
    with pytest.raises(ClientError, match="ExecutionAlreadyExists"):
        states.start_execution(**start)
    assert len(machine.executions) == 1
