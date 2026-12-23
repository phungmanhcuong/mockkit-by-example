"""The payment provider, both ways: our calls to it, and its signed calls to us."""

import base64
import json

import pytest
import returns_roles
from mockkit import sources
from returns_world import ID

from returns import payment, webhook

WORLD = "mocks/world.json"
ours = pytest.mark.mockkit(WORLD, policy=returns_roles.policy("refund", "undo"))
theirs = pytest.mark.mockkit(WORLD, policy=returns_roles.policy("webhook"))

# --- we call them


@ours
@pytest.mark.parametrize(
    ("answer", "result"),
    [
        ({"status": 201, "json": {"status": "pending"}}, "pending"),
        ({"status": 200, "json": {"status": "paid"}}, "paid"),
        ({"status": 422, "json": {"error": "card closed"}}, "declined"),
    ],
)
def test_what_the_provider_says_to_a_refund(refunds, answer, result):
    refunds(answer)
    assert payment.refund("r.1", 4200) == result


@ours
@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"status": 429, "json": {"error": "later"}},
        {"status": 200, "text": "<html>maintenance</html>"},
        {"status": 200, "json": ["paid"]},
        {"status": 200, "json": {"status": "PAID?"}},
        {"fault": "connection_reset"},
        {"fault": "empty_response"},
    ],
    ids=["500", "429", "html", "list", "unknown-word", "reset", "hung-up"],
)
def test_an_unclear_answer_is_never_paid_or_declined(refunds, answer):
    refunds(answer)
    with pytest.raises(payment.Unavailable):
        payment.refund("r.1", 4200)


@pytest.mark.mockkit("mocks/rotated_key.json", WORLD, policy=returns_roles.policy("refund"))
def test_a_rotated_key_is_read_again_at_once(mockkit):
    """The key changes between two refunds. The second meets a 401, reads the new key and succeeds."""
    assert payment.refund("r.1", 1) == "pending"
    assert payment.refund("r.2", 1) == "pending"
    mockkit.verify("secretsmanager.GetSecretValue", times=2)
    sent = [c.request["headers"]["authorization"] for c in mockkit.calls if c.kind == "http"]
    assert sent == ["Bearer key-1", "Bearer key-1", "Bearer key-2"]


@ours
def test_a_key_that_is_wrong_is_tried_twice_and_not_forever(mockkit, refunds):
    refunds({"status": 401}, {"status": 401})
    with pytest.raises(payment.Unavailable, match="401"):
        payment.refund("r.1", 4200)


@ours
@pytest.mark.parametrize(
    ("status", "raises"), [(200, None), (404, None), (409, "CannotCancel"), (503, "Unavailable")]
)
def test_cancelling(refunds, status, raises):
    """404 is fine: our refund never reached them. 409 is not: the money is gone."""
    refunds({"status": status}, path="/v1/refunds/r.1/cancel")
    if raises:
        with pytest.raises(getattr(payment, raises)):
            payment.cancel("r.1")
    else:
        payment.cancel("r.1")


@pytest.mark.mockkit(WORLD, "mocks/contract.json")
def test_our_calls_follow_the_providers_contract():
    """specs/payments.yaml: a request with a missing field, header or a wrong type fails here."""
    assert payment.refund(f"{ID}.1", 4200) == "pending"
    payment.cancel(f"{ID}.1")


# --- they call us


@theirs
def test_a_signed_call_wakes_the_workflow(mockkit, claims, machine, provider_calls):
    claims(status="REFUNDING", attempt=1, token="token-1")
    mockkit.answer("stepfunctions.SendTaskSuccess", lambda r: {}, lenient=True)
    provider_status = provider_calls("paid")
    assert (provider_status, claims()["refund"]) == (204, "paid")


@theirs
@pytest.mark.parametrize(
    "call",
    [
        {"key": b"somebody else's"},
        {"age": 301},
        {"age": -301},
        {"header": ""},
        {"header": "t=1,v1=zz"},
        {"body": json.dumps({"reference": f"{ID}.1", "status": "paid", "more": "x" * 5000})},
    ],
    ids=["wrong-key", "too-old", "from-the-future", "unsigned", "nonsense", "too-long-for-kms"],
)
def test_a_call_we_cannot_trust_changes_nothing(claims, provider_calls, call):
    claims(status="REFUNDING", attempt=1, token="token-1")
    assert provider_calls("paid", **call) == 401
    assert "refund" not in claims()


@theirs
def test_a_changed_body_breaks_the_signature(mockkit, claims, kms):
    """Signed for `declined`, sent with `paid`, and in Base64 as API Gateway may deliver it."""
    import hashlib
    import hmac

    from returns_world import KEY

    claims(status="REFUNDING", attempt=1, token="token-1")
    at = int(mockkit.clock.now().timestamp())
    signed, sent = (json.dumps({"reference": f"{ID}.1", "status": s}).encode() for s in ("declined", "paid"))
    statuses = []
    for body in (signed, sent):
        mac = hmac.new(KEY, f"{at}.".encode() + signed, hashlib.sha256).hexdigest()
        event = sources.http_api(
            "POST",
            "/payments/events",
            body="",
            route="POST /payments/events",
            headers={"payment-signature": f"t={at},v1={mac}"},
            clock=mockkit.clock,
        )
        event |= {"body": base64.b64encode(body).decode(), "isBase64Encoded": True}
        if body == signed:
            mockkit.answer("stepfunctions.SendTaskSuccess", lambda r: {})
        statuses.append(mockkit.invoke(webhook.handler, event).status)
    assert statuses == [204, 401]
    assert claims()["refund"] == "declined"


@pytest.mark.mockkit(WORLD, "mocks/kms_down.json", policy=returns_roles.policy("webhook"))
def test_when_kms_is_down_the_provider_is_asked_to_call_again(claims, mockkit):
    """Neither trusted nor refused: with a 401 the provider would give up, and the result would be lost."""
    claims(status="REFUNDING", attempt=1, token="token-1")
    at = int(mockkit.clock.now().timestamp())
    event = sources.http_api(
        "POST",
        "/payments/events",
        body="{}",
        route="POST /payments/events",
        headers={"payment-signature": f"t={at},v1={'0' * 64}"},
        clock=mockkit.clock,
    )
    assert mockkit.invoke(webhook.handler, event).status == 503


@theirs
def test_a_refund_that_is_only_begun_is_no_result(claims, provider_calls):
    claims(status="REFUNDING", attempt=1, token="token-1")
    assert provider_calls("pending") == 204
    assert "refund" not in claims()


@theirs
@pytest.mark.parametrize(
    "claim",
    [
        {"status": "REVIEW", "attempt": 1},
        {"status": "REFUNDING", "attempt": 2, "token": "token-9"},
        {"status": "REFUNDING", "attempt": 1, "token": "token-1", "refund": "declined"},
        None,
    ],
    ids=["after-the-undo", "of-an-old-attempt", "the-opposite-of-before", "unknown-claim"],
)
def test_a_result_that_fits_nothing_goes_to_the_staff(claims, provider_calls, claim, staff):
    """Money may have moved. The provider gets its 204, a person gets a message, the claim stays as it is."""
    before = claims(**claim) if claim else None
    assert provider_calls("paid") == 204
    assert claims() == before
    assert staff() == [{"kind": "late", "id": ID, "reference": f"{ID}.1", "result": "paid"}]


@theirs
def test_the_same_result_again_after_the_end_is_no_news(claims, provider_calls, staff):
    claims(status="CLOSED", attempt=1, token="token-1", refund="paid")
    assert provider_calls("paid") == 204
    assert staff() == []
