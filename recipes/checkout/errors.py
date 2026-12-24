"""What can go wrong, for all files.

A file says what is wrong; only the handlers make an HTTP answer of it.
"""

from typing import Any


class Problem(Exception):
    """A final no, with the HTTP status and what the customer may know."""

    status = 409

    def __init__(self, text: str, **more: Any) -> None:
        super().__init__(text)
        self.more = more


class Unavailable(Problem):
    """Nobody knows yet. The same request may work in a minute, so nothing is undone."""

    status = 503
