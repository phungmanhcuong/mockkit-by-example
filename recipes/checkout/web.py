"""What the two functions behind the API have in common: who asks, and how an answer looks."""

import json
from collections.abc import Callable
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from checkout.errors import Problem


def customer(event: dict[str, Any]) -> str:
    return str(event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"])


def reply(status: int, body: dict[str, Any]) -> dict[str, Any]:
    headers = {"content-type": "application/json"} | ({"retry-after": "5"} if status == 503 else {})
    return {"statusCode": status, "headers": headers, "body": json.dumps(body)}


def answer(work: Callable[[], tuple[int, dict[str, Any]]]) -> dict[str, Any]:
    """The one place where errors become HTTP."""
    try:
        return reply(*work())
    except Problem as e:
        return reply(e.status, {"error": str(e), **e.more})
    except (ClientError, BotoCoreError) as e:
        print(
            json.dumps({"error": f"{type(e).__name__}: {e}"})
        )  # for us; the customer does not read our ARNs
        return reply(503, {"error": "please try again"})
