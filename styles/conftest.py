"""The request that every style sends."""

import pytest
import reserve
from mockkit import sources


@pytest.fixture
def buy(mockkit):
    """`buy("kettle", 2)`: a customer's request. The Lambda runs here."""

    def send(sku="kettle", qty=2):
        event = sources.http_api("POST", "/reserve", json={"sku": sku, "qty": qty}, route="POST /reserve")
        return mockkit.invoke(reserve.handler, event)

    return send
