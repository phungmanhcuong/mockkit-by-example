"""Every ten minutes: gives up orders that were left open.

Their customers went away while a part was out of reach.
"""

import json
from typing import Any

from checkout import orders, undo

AFTER_S = 900


def handler(event: dict[str, Any], context: Any) -> dict[str, int]:
    given_up, unfinished = 0, 0
    for order in orders.forgotten(AFTER_S):
        order = orders.move(order, "OPEN", "FAILED", why="not finished in time", status=409, more={})
        if order["state"] == "FAILED":  # else the customer came back at this moment
            given_up += 1
            unfinished += bool(undo.everything(order))
    print(json.dumps({"given up": given_up, "unfinished": unfinished}))
    if unfinished:
        raise RuntimeError(f"{unfinished} orders are not undone")  # an alarm: nobody will ask for them again
    return {"given up": given_up}
