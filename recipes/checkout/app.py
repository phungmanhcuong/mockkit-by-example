"""POST /checkouts.

This file knows the order of the work and nothing else: every part has a file of its own.

First everything that can be asked without a trace, then the order is written down, then what costs
something. When a part says no, the order fails and all is undone. When a part is out of reach, nothing is
undone: the customer sends the same request again, and the work goes on where it stopped.
"""

from typing import Any

from checkout import (
    basket,
    catalog,
    customers,
    news,
    orders,
    payment,
    pricing,
    shipping,
    stock,
    undo,
    vouchers,
    web,
)
from checkout.errors import Problem, Unavailable


class PriceChanged(Problem):
    pass


class KeyReused(Problem):
    status = 422


def calculate(customer: str, order_id: str, wanted: basket.Basket) -> dict[str, Any]:
    """What will be in the order, if the customer saw the same price."""
    products = catalog.look_up([sku for sku, _ in wanted.lines])
    lines = [{"sku": sku, "qty": qty, "cents": products[sku]["cents"]} for sku, qty in wanted.lines]
    grams = sum(products[sku]["grams"] * qty for sku, qty in wanted.lines)
    voucher = vouchers.look(wanted.voucher, order_id) if wanted.voucher else None
    price = pricing.total(
        lines, wanted.country, customers.group(customer), voucher, shipping.cost(wanted.country, grams)
    )
    if price["total"] != wanted.shown:
        raise PriceChanged("the price has changed", total=price["total"])
    return {
        "lines": lines,
        "price": price,
        "voucher": wanted.voucher,
        "card": wanted.card,
        "asked": str(wanted),
    }


def carry_out(order: dict[str, Any]) -> dict[str, Any]:
    """What costs something. Every step may have been done before, by a try that did not get to the end."""
    try:
        vouchers.redeem(order)
        stock.reserve(order)
        payment.charge(order)
    except Unavailable:
        raise
    except Problem as e:
        return orders.move(order, "OPEN", "FAILED", why=str(e), status=e.status, more=e.more)
    paid = orders.move(order, "OPEN", "PAID")
    if paid["state"] == "PAID":
        news.tell("OrderPaid", paid)
    return paid


def check_out(customer: str, key: str, body: str | None) -> tuple[int, dict[str, Any]]:
    wanted, order_id = basket.parse(body), orders.id_for(customer, key)
    order = orders.find(order_id)
    if order is None:
        order = orders.open_({"pk": order_id, "customer": customer, **calculate(customer, order_id, wanted)})
    if order["asked"] != str(wanted):
        raise KeyReused("this key was used for another basket")
    if order["state"] == "OPEN":
        order = carry_out(order)
    if order["state"] == "FAILED":
        undo.everything(order)  # each time: the first try may have died here
        return order["status"], {"error": order["why"], **order["more"]}
    return 200, {"id": order["pk"], "state": order["state"], **order["price"]}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    def work() -> tuple[int, dict[str, Any]]:
        key = event["headers"].get("idempotency-key")
        if not key:
            raise basket.Invalid("an Idempotency-Key, please")
        return check_out(web.customer(event), key, event.get("body"))

    return web.answer(work)
