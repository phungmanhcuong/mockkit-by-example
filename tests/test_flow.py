"""From the request to the shipped order: the API, the queue and the worker together."""

import pytest
from mockkit import sources

from orders import api, worker

ORDER = {"sku": "kettle", "qty": 2}


def post():
    return sources.http_api(
        "POST", "/orders", json=ORDER, route="POST /orders", headers={"idempotency-key": "k-1"}
    )


def on_ship(story):
    """The queue's settings in terraform/main.tf."""
    story.on(
        "ship",
        "the order is shipped",
        worker.handler,
        batch_size=5,
        report_batch_item_failures=True,
        max_receive_count=5,
        dead_letter="ship-dead",
        timeout=90,
    )


@pytest.mark.mockkit
@pytest.mark.parametrize("delivery", ["after", "at_once", "twice"])
def test_an_order_is_shipped_once_however_its_message_arrives(story, mockkit, delivery):
    story.delivery = delivery
    on_ship(story)
    created = story.when("Ann orders 2 kettles", mockkit.invoke, api.handler, post())
    with story.then("the API shows the order with its label"):
        path = f"/orders/{created.value.json()['id']}"
        shown = mockkit.invoke(api.handler, sources.http_api("GET", path, route="GET /orders/{id}")).json()
        assert (shown["status"], shown["label"]) == ("SHIPPED", "L-77")
    with story.then("the carrier sold one label"):
        assert len(mockkit.http.calls) == 1


@pytest.mark.mockkit
def test_an_order_nobody_can_ship_ends_in_the_dead_letter_queue(story, mockkit):
    on_ship(story)
    created = story.when("Ann orders while the carrier is down", mockkit.invoke, api.handler, post())
    with story.then("five tries later its message waits for a person"):
        assert story.dead_letters("ship-dead") == [f'{{"order_id": "{created.value.json()["id"]}"}}']
        assert len(mockkit.http.calls) == 5
