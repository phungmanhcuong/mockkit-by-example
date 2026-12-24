"""POST /orders/{id}/cancellation. Uses the same files as app.py, so both must agree on what they mean."""

from typing import Any

from checkout import news, orders, undo, web
from checkout.errors import Problem, Unavailable


class NoOrder(Problem):
    status = 404


def cancel(customer: str, order_id: str) -> tuple[int, dict[str, Any]]:
    order = orders.find(order_id)
    if order is None or order["customer"] != customer:
        raise NoOrder("no such order")
    was = order["state"]
    order = orders.move(order, "PAID", "CANCELLED") if was == "PAID" else order
    if order["state"] != "CANCELLED":
        raise Problem("only a paid order can be cancelled")
    if left := undo.everything(order):  # the state is written already, so the next request goes on here
        raise Unavailable("not finished yet, please send it again", left=left)
    if was == "PAID":
        news.tell("OrderCancelled", order)
    return 200, {"id": order_id, "state": "CANCELLED"}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return web.answer(lambda: cancel(web.customer(event), event["pathParameters"]["id"]))
