"""The carrier's web API: held to its OpenAPI contract, and broken in every way a network can break."""

import pytest
import urllib3

from orders import carrier

ENV = {"CARRIER_URL": "{url}", "CARRIER_TOKEN_PARAMETER": "/carrier-token"}


@pytest.mark.mockkit("mocks/carrier/contract.json", env=ENV)
def test_request_and_answer_follow_the_carriers_contract(mockkit):
    """The mock file names specs/carrier.yaml: a request or a stub that breaks it fails the test."""
    assert carrier.buy_label("o-1", "kettle", 2) == "L-o-1-2"  # made from the request: `"template": true`


@pytest.mark.mockkit("mocks/carrier/contract.json", env=ENV)
def test_the_token_is_read_once(mockkit):
    carrier.buy_label("o-1", "kettle", 1)
    carrier.buy_label("o-2", "kettle", 1)
    mockkit.verify("ssm.GetParameter")
    calls = mockkit.verify("POST /v1/labels", times=2)
    assert [c.request["headers"]["idempotency-key"] for c in calls] == ["o-1", "o-2"]


@pytest.mark.parametrize("problem", ["connection_reset", "empty_response"])
@pytest.mark.mockkit("mocks/carrier/token.json", env=ENV)
def test_a_broken_connection_is_worth_another_try(mockkit, problem):
    mockkit.http.add([{"method": "POST", "path": "/v1/labels", "fault": problem}])
    with pytest.raises(carrier.Unavailable, match="no answer"):
        carrier.buy_label("o-1", "kettle", 2)


@pytest.mark.mockkit("mocks/carrier/token.json", env=ENV)
def test_a_slow_carrier_is_not_waited_for(mockkit, monkeypatch):
    """A real server that answers late, and a client with its limit turned down to 0.2 s."""
    monkeypatch.setattr(carrier, "_http", urllib3.PoolManager(timeout=0.2, retries=False))
    mockkit.http.add([{"method": "POST", "path": "/v1/labels", "delay": 0.6, "json": {"label": "late"}}])
    with pytest.raises(carrier.Unavailable, match="ReadTimeoutError"):
        carrier.buy_label("o-1", "kettle", 2)
