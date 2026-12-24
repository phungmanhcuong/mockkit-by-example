"""What a basket costs. No table, no clock, no web: the same input gives the same price."""

from typing import Any

from checkout import money

TAX = {"DE": 19, "SG": 9, "US": 0}
MANY, MANY_RATE = 10, 5  # ten or more of one thing: 5 % off that line
STAFF_RATE = 20
FREE_SHIPPING_FROM = 10_000


def total(
    lines: list[dict[str, Any]], country: str, group: str, voucher: dict[str, Any] | None, shipping: int
) -> dict[str, Any]:
    """Each line gets its own share of the discount: when it is sent back alone, that is what is paid back."""
    before = [line["cents"] * line["qty"] for line in lines]
    off = [
        money.percent(cents, MANY_RATE) if line["qty"] >= MANY else 0
        for line, cents in zip(lines, before, strict=True)
    ]
    left = [cents - o for cents, o in zip(before, off, strict=True)]
    if group == "staff":  # instead of a voucher, not on top of it
        more = money.percent(sum(left), STAFF_RATE)
    elif voucher and sum(left) >= voucher.get("min", 0):
        more = voucher["cents"] if "cents" in voucher else money.percent(sum(left), voucher["percent"])
    else:
        more = 0
    shares = money.spread(min(more, sum(left)), left)
    goods = [cents - share for cents, share in zip(left, shares, strict=True)]
    shipping = 0 if sum(goods) >= FREE_SHIPPING_FROM else shipping
    amount = sum(goods) + shipping
    return {
        "lines": goods,
        "discount": sum(before) - sum(goods),
        "shipping": shipping,
        "tax": money.included_tax(amount, TAX[country]),
        "total": amount,
    }
