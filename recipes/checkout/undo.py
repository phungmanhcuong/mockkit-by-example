"""Takes an order back: money, stock, voucher.

Each file does nothing if there is nothing to undo, so this can run again and again, and it needs no list of
what was done.
"""

import json
from typing import Any

from checkout import payment, stock, vouchers


def everything(order: dict[str, Any]) -> list[str]:
    """Tries all three, also when the first fails. Returns what is still to be undone."""
    left = []
    for name, step in (("payment", payment.refund), ("stock", stock.release), ("voucher", vouchers.release)):
        try:
            step(order)
        except Exception as e:  # whatever it was, the other two must get their turn
            print(json.dumps({"order": order["pk"], "not undone": name, "error": f"{type(e).__name__}: {e}"}))
            left.append(name)
    return left
