"""An API we do not own: every wrong answer the carrier can give, and what then happens to the order.

`test_carrier.py` looks at the client alone. Here the worker runs: the question is where the order ends.
"""

import json
import re
from pathlib import Path

import boto3
import pytest
import roles
import urllib3

from orders import carrier, worker

pytestmark = pytest.mark.mockkit("mocks/external/orders.json", policy=roles.policy("worker"))
LABELS = {"method": "POST", "path": "/v1/labels"}


def ship(mockkit, *order_ids):
    """Run the worker on one batch; the orders whose messages go back to the queue."""
    records = [{"messageId": i, "body": json.dumps({"order_id": i})} for i in order_ids]
    answer = mockkit.invoke(worker.handler, {"Records": records})
    return [f["itemIdentifier"] for f in answer["batchItemFailures"]]


def saved(order_id):
    return boto3.resource("dynamodb").Table("orders").get_item(Key={"pk": order_id})["Item"]


HTML = {"text": "<html>Bad gateway</html>", "headers": {"content-type": "text/html"}}


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 500, "json": {"error": "oops"}}, id="500"),
        pytest.param({"status": 502, **HTML}, id="502-html"),
        pytest.param({"status": 403, "json": {"error": "no"}}, id="403"),
        pytest.param({"status": 404, "json": {"error": "no"}}, id="404-moved-api"),
        pytest.param({"status": 200, **HTML}, id="200-html"),
        pytest.param({"status": 201, "text": ""}, id="201-empty"),
        pytest.param({"status": 201, "json": {"id": 7}}, id="201-without-label"),
        pytest.param({"status": 201, "json": ["L-1"]}, id="201-a-list"),
        pytest.param({"status": 422, **HTML}, id="422-html"),
        pytest.param({"fault": "connection_reset"}, id="reset"),
        pytest.param({"fault": "empty_response"}, id="hung-up"),
    ],
)
def test_an_answer_that_is_no_label_ships_nothing(mockkit, answer):
    """The order stays NEW and its message goes back: never shipped, and never rejected by mistake."""
    mockkit.http.add([{**LABELS, **answer}])
    assert ship(mockkit, "o-1") == ["o-1"]
    assert saved("o-1")["status"] == "NEW"


@pytest.mark.xfail(strict=True, reason="known bug: the order is SHIPPED with the label 'None' or ''")
@pytest.mark.parametrize("label", [None, ""], ids=["null", "empty"])
def test_an_empty_label_ships_nothing(mockkit, label):
    mockkit.http.add([{**LABELS, "status": 201, "json": {"label": label}}])
    ship(mockkit, "o-1")
    assert saved("o-1")["status"] == "NEW"


def test_a_redirect_is_not_followed(mockkit):
    """It would carry our token to another address. No stub answers /elsewhere: a call fails the test."""
    mockkit.http.add([{**LABELS, "status": 307, "headers": {"location": f"{mockkit.url}/elsewhere"}}])
    assert ship(mockkit, "o-1") == ["o-1"]
    assert [c.target for c in mockkit.calls if c.kind == "http"] == ["POST /v1/labels"]


def test_five_orders_with_five_answers_do_not_disturb_each_other(mockkit):
    """One batch: sold, refused, too busy, hung up, sold."""
    answers = [
        {"status": 201, "json": {"label": "L-1"}},
        {"status": 422, "json": {"error": "too heavy"}},
        {"status": 429, "json": {"error": "slow down"}, "headers": {"retry-after": "30"}},
        {"fault": "empty_response"},
        {"status": 201, "json": {"label": "L-5"}},
    ]
    mockkit.http.add(
        [{**LABELS, "match": {"json": {"order_id": f"o-{n}"}}, **a} for n, a in enumerate(answers, 1)]
    )
    assert ship(mockkit, "o-1", "o-2", "o-3", "o-4", "o-5") == ["o-3", "o-4"]
    assert [saved(f"o-{n}")["status"] for n in range(1, 6)] == [
        "SHIPPED",
        "REJECTED",
        "NEW",
        "NEW",
        "SHIPPED",
    ]
    assert (saved("o-1")["label"], saved("o-2")["reason"], saved("o-5")["label"]) == (
        "L-1",
        "too heavy",
        "L-5",
    )


def test_a_label_whose_answer_got_lost_is_not_bought_twice(mockkit):
    """The carrier sold the label and the line broke. The next try has the same key, and gets that label."""
    same_key = {"match": {"headers": {"idempotency-key": "o-1"}}}
    mockkit.http.add(
        [
            {**LABELS, **same_key, "fault": "empty_response", "times": 1},
            {**LABELS, **same_key, "status": 200, "json": {"label": "L-1"}, "times": 1},
        ]
    )
    assert ship(mockkit, "o-1") == ["o-1"]
    assert ship(mockkit, "o-1") == []
    assert saved("o-1")["label"] == "L-1"


def test_the_carriers_reason_is_kept_as_it_is(mockkit):
    reason = "Không gửi được: “ấm” > 30 kg 📦"
    mockkit.http.add([{**LABELS, "status": 422, "json": {"error": reason}}])
    assert ship(mockkit, "o-1") == []
    assert saved("o-1")["reason"] == reason


@pytest.mark.xfail(strict=True, reason="known bug: a running worker keeps the old token")
@pytest.mark.mockkit("mocks/external/new_token.json", policy=roles.policy("worker"))
def test_a_new_token_is_picked_up(mockkit):
    """The carrier's token is changed. The first try meets a 401; the next one should read the new token."""
    assert ship(mockkit, "o-1") == ["o-1"]
    assert ship(mockkit, "o-1") == []


# --- the connection itself


@pytest.mark.mockkit("mocks/carrier/token.json", tls=True)
def test_a_certificate_nobody_vouches_for_is_refused(mockkit, monkeypatch):
    """`tls=True`: the stand-in speaks HTTPS, with a certificate the client does not know."""
    monkeypatch.setenv("CARRIER_URL", mockkit.url)
    monkeypatch.setenv("CARRIER_TOKEN_PARAMETER", "/carrier-token")
    with pytest.raises(carrier.Unavailable, match="SSLError"):
        carrier.buy_label("o-1", "kettle", 2)


@pytest.mark.mockkit("mocks/carrier/token.json", tls=True)
def test_a_certificate_the_client_knows_is_accepted(mockkit, monkeypatch):
    """The other half: without it, the test above would also pass if HTTPS never worked."""
    monkeypatch.setenv("CARRIER_URL", mockkit.url)
    monkeypatch.setenv("CARRIER_TOKEN_PARAMETER", "/carrier-token")
    monkeypatch.setattr(carrier, "_http", urllib3.PoolManager(ca_certs=mockkit.http.ca_cert, retries=False))
    mockkit.http.add([{**LABELS, "status": 201, "json": {"label": "L-1"}}])
    assert carrier.buy_label("o-1", "kettle", 2) == "L-1"


@pytest.mark.mockkit
def test_a_slow_carrier_cannot_use_up_the_workers_time():
    """Five orders, each at the client's limit, must end before Lambda stops the worker."""
    main = (Path(__file__).parents[1] / "terraform/main.tf").read_text()
    seconds, batch = (
        int(re.search(p, main)[1]) for p in (r"worker_timeout = (\d+)", r"batch_size\s+= (\d+)")
    )
    limit = carrier._http.connection_pool_kw["timeout"]
    assert batch * (limit.connect_timeout + limit.read_timeout) < seconds
