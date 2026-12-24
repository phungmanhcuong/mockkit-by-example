"""LEVEL 1, a file alone: a company on the web, and a key that is kept in memory."""

import pytest

from checkout import payment

pytestmark = pytest.mark.mockkit("mocks/payment.json", weather="calm")
CHARGES, REFUNDS = "POST /pay/charges", "POST /pay/refunds"


@pytest.fixture(autouse=True)
def keys(mockkit):
    """The key store gives `key-1`, and from the second time on `key-2`."""
    stub = {"service": "ssm", "operation": "GetParameter"}
    first, then = ({"response": {"Parameter": {"Value": f"key-{n}"}}, "lenient": True} for n in (1, 2))
    mockkit.load_doc({"aws": [{**stub, **first, "times": 1}, {**stub, **then}]})


def test_a_charge(says, order, mockkit):
    says(CHARGES, status=201, json={})
    payment.charge(order())
    (sent,) = mockkit.verify(CHARGES)
    assert sent.request["json"] == {"card": "tok-1", "cents": 8_780}
    assert sent.request["headers"]["idempotency-key"] == "o-1/charges"
    assert sent.request["headers"]["authorization"] == "Bearer key-1"


def test_the_key_is_asked_for_once(says, order, mockkit):
    says(CHARGES, status=201, json={})
    says(REFUNDS, status=201, json={})
    payment.charge(order())
    payment.refund(order())
    mockkit.verify("ssm.GetParameter", times=1)


def test_the_key_was_changed(says, order, mockkit):
    says(CHARGES, match={"headers": {"authorization": "Bearer key-1"}}, status=401, json={})
    says(CHARGES, match={"headers": {"authorization": "Bearer key-2"}}, status=201, json={})
    payment.charge(order())
    mockkit.verify("ssm.GetParameter", times=2)


def test_no_key_works(says, order, mockkit):
    """That is our problem and not the customer's card. And it asks twice, not for ever."""
    says(CHARGES, status=401, json={})
    with pytest.raises(payment.Unavailable):
        payment.charge(order())
    mockkit.verify(CHARGES, times=2)


def test_the_card_is_declined(says, order):
    says(CHARGES, status=402, json={"reason": "expired"})
    with pytest.raises(payment.Declined) as e:
        payment.charge(order())
    assert (e.value.status, e.value.more) == (402, {"reason": "expired"})


@pytest.mark.parametrize(
    "trouble", [{"status": 503}, {"fault": "connection_reset"}, {"fault": "empty_response"}]
)
def test_nobody_knows_whether_the_card_was_charged(says, order, trouble):
    """So it must not be called "declined": app.py would undo the order and tell the customer to pay again."""
    says(CHARGES, **trouble)
    with pytest.raises(payment.Unavailable):
        payment.charge(order())


def test_a_refund_for_something_that_was_never_charged(says, order):
    says(REFUNDS, status=404, json={"reason": "no such charge"})
    payment.refund(order())


def test_a_refund_that_is_refused(says, order):
    """Never in silence: it is the customer's money."""
    says(REFUNDS, status=409, json={"reason": "in dispute"})
    with pytest.raises(payment.Unavailable, match="in dispute"):
        payment.refund(order())
