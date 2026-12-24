"""LEVEL 3, the other two functions.

They share the files of app.py: each works on what app.py has left behind.
"""

import json

import pytest
from botocore.exceptions import ClientError
from mockkit import sources

from checkout import orders
from checkout.conftest import HERE

pytestmark = pytest.mark.mockkit("mocks/shop.json", weather="calm")

FULL = {"kettle": 5, "mug": 20, "teapot": 1}


def token(customer):
    return {"jwt": {"claims": {"sub": customer}, "scopes": None}}


@pytest.fixture
def buy(run):
    def send(key="k-1"):
        lines = [{"sku": "kettle", "qty": 2}, {"sku": "mug", "qty": 1}]
        body = {"lines": lines, "country": "DE", "card": "tok-1", "voucher": "TEN", "total": 8_780}
        more = {"headers": {"idempotency-key": key}, "route": "POST /checkouts", "authorizer": token("ann")}
        return run(sources.http_api("POST", "/checkouts", json=body, **more))

    return send


@pytest.fixture
def cancel(run):
    def send(order, customer="ann"):
        more = {"route": "POST /orders/{id}/cancellation", "authorizer": token(customer)}
        return run(sources.http_api("POST", f"/orders/{order}/cancellation", **more), "cancel")

    return send


@pytest.fixture
def sweep(run):
    return lambda: run({"source": "aws.events"}, "sweep")


@pytest.fixture
def stock(mockkit):
    return lambda: {i["pk"]: i["qty"] for i in mockkit.items("stock")}


def test_buy_and_cancel(buy, cancel, stock, mockkit):
    order = buy().json()["id"]
    assert [cancel(order).status, cancel(order).status] == [200, 200]  # the second one changes nothing
    assert stock() == FULL
    assert "used_by" not in next(v for v in mockkit.items("vouchers") if v["pk"] == "TEN")
    assert [m["detail-type"] for m in mockkit.messages("heard")] == ["OrderPaid", "OrderCancelled"]


def test_the_refund_names_the_charge(buy, cancel, mockkit):
    """`charge` and `refund` run in two functions, days apart. Both must build the same name."""
    cancel(buy().json()["id"])
    (charge,), (refund,) = mockkit.verify("POST /pay/charges"), mockkit.verify("POST /pay/refunds")
    assert refund.request["json"] == {"charge": charge.request["headers"]["idempotency-key"]}


def test_the_payment_company_is_down_for_a_while(buy, cancel, says, stock):
    """The rest is undone already. The second request does what is left and puts nothing back twice."""
    says("POST /pay/refunds", status=503, times=1)
    order = buy().json()["id"]
    first = cancel(order)
    assert (first.status, first.json()["left"]) == (503, ["payment"])
    assert stock() == FULL
    assert cancel(order).status == 200
    assert stock() == FULL


def test_the_order_of_somebody_else(buy, cancel):
    order = buy().json()["id"]
    assert cancel(order, customer="bob").json() == cancel("nothing", customer="bob").json()


def test_an_order_that_is_not_paid(buy, cancel, says):
    says("POST /pay/charges", fault="connection_reset", times=1)
    assert buy().status == 503
    order = buy().json()["id"]
    assert cancel(order).status == 200
    assert buy().json()["state"] == "CANCELLED"  # the first key again: it does not buy a second time


def test_a_failed_order_cannot_be_cancelled(buy, cancel, says, mockkit):
    says("POST /pay/charges", status=402, json={})
    buy()
    assert cancel(mockkit.items("orders")[0]["pk"]).status == 409


@pytest.fixture
def left_open(buy, says):
    """The payment company does not answer, and the customer goes away."""
    says("POST /pay/charges", fault="connection_reset", times=1)
    assert buy().status == 503


def test_a_customer_who_went_away(left_open, sweep, stock, mockkit):
    mockkit.clock.advance(minutes=15)
    assert sweep() == {"given up": 0}  # not before they are over
    mockkit.clock.advance(seconds=1)
    assert sweep() == {"given up": 1}
    assert stock() == FULL
    mockkit.verify("POST /pay/refunds", times=1)  # it may have been charged


def test_a_customer_who_comes_back_too_late(left_open, sweep, buy, mockkit):
    mockkit.clock.advance(minutes=16)
    sweep()
    answer = buy()
    assert (answer.status, answer.json()) == (409, {"error": "not finished in time"})


def test_a_customer_who_comes_back_at_that_moment(left_open, buy, sweep, stock, mockkit):
    """An index is always a little behind: it still says OPEN when the order is paid. The table decides."""
    old = {k: v for k, v in mockkit.items("orders")[0].items() if k in ("pk", "state", "opened")}
    assert buy().json()["state"] == "PAID"
    mockkit.clock.advance(minutes=16)
    mockkit.answer("dynamodb.Query", lambda request: {"Items": [old]}, plain=True)
    assert sweep() == {"given up": 0}
    assert stock() != FULL


@pytest.fixture
def no_refunds(says):
    says("POST /pay/refunds", status=503)


def test_something_cannot_be_undone(no_refunds, left_open, sweep, mockkit):
    """No customer will ask again for this one, so the function fails and the alarm rings."""
    mockkit.clock.advance(minutes=16)
    with pytest.raises(RuntimeError, match="1 orders are not undone"):
        sweep()


def test_the_roles_fit(left_open, buy, cancel, sweep, mockkit):
    mockkit.clock.advance(minutes=16)
    sweep()
    cancel(buy("k-2").json()["id"])
    lines = [line for line in mockkit.unused_permissions() if "logs:" not in line]
    spare = [line.split(" (")[0] for line in lines if line.startswith(("cancel: ", "sweep: "))]
    # not to spare: `orders.move` reads the order when somebody else was faster, see the test above
    assert spare == ["sweep: dynamodb:GetItem"]


def test_a_shared_file_can_do_more_than_a_function_may(mockkit, order):
    """`sweep` uses `orders.forgotten` and `orders.move`. To make orders there, it needs a wider role."""
    role = json.loads((HERE / "roles/sweep.json").read_text(encoding="utf-8"))
    with mockkit.as_role(role, "sweep"):
        assert orders.forgotten(900) == []
        with pytest.raises(ClientError, match="sweep is not authorized to perform: dynamodb:PutItem"):
            orders.open_(order())
