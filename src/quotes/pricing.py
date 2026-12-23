"""What `quote` and `reprice` share: a basket priced by two other functions."""

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import call

CHUNK = 10  # lines in one call of `discount`
AT_ONCE = 4


def total(country: str, lines: list[dict[str, Any]]) -> dict[str, int]:
    chunks = [lines[i : i + CHUNK] for i in range(0, len(lines), CHUNK)]
    call.client()  # made before the threads start: boto3 must not make a client in several threads at once
    with ThreadPoolExecutor(AT_ONCE) as pool:
        answers = pool.map(lambda c: call.ask(os.environ["DISCOUNT_FUNCTION"], {"lines": c}), chunks)
        net = sum(sum(a["net_cents"]) for a in answers)
    tax = call.ask(os.environ["TAX_FUNCTION"], {"country": country, "net_cents": net})
    return {"net_cents": net, "tax_cents": tax["tax_cents"]}
