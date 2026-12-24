"""The shop's web API. The only file that knows its addresses, its answers and how it fails."""

import json

import urllib3


class NoAnswer(Exception):
    """The shop could not be asked. It may work in a moment."""


class Shop:
    def __init__(self, url: str) -> None:
        self._url = url.rstrip("/")
        self._http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=1, read=3), retries=False)

    def due(self, order: str) -> int | None:
        """What is still to pay for an order, in cents. None: there is no such order."""
        try:
            answer = self._http.request("GET", f"{self._url}/orders/{order}")
        except urllib3.exceptions.HTTPError as e:
            raise NoAnswer(type(e).__name__) from None
        if answer.status == 404:
            return None
        if answer.status != 200:
            raise NoAnswer(f"status {answer.status}")
        return int(json.loads(answer.data)["due_cents"])
