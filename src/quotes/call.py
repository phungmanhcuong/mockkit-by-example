"""How one Lambda function calls another: `ask` waits for the answer, `tell` does not."""

import json
from functools import cache
from typing import Any

import boto3
from botocore.config import Config

# Lambda may run a function twice when the client gives up too early and tries again: wait longer than any
# function that is asked may run (terraform/quotes.tf: 10 s).
CONFIG = Config(connect_timeout=2, read_timeout=15, retries={"mode": "standard", "total_max_attempts": 3})


@cache
def client() -> Any:
    return boto3.client("lambda", config=CONFIG)


class Failed(Exception):
    """The function ran and failed. `kind` is the class of its error."""

    def __init__(self, function: str, error: dict[str, Any]) -> None:
        self.kind = error.get("errorType", "")
        self.message = error.get("errorMessage", "")
        super().__init__(f"{function}: {self.kind}: {self.message}")


def ask(function: str, payload: dict[str, Any]) -> Any:
    answer = client().invoke(FunctionName=function, Payload=json.dumps(payload).encode())
    body = json.loads(answer["Payload"].read())
    if "FunctionError" in answer:  # the status is 200 all the same: the call worked, the function did not
        raise Failed(function, body)
    return body


def tell(function: str, payload: dict[str, Any]) -> None:
    """Lambda keeps the event and tries three times. An error of the function never comes back here."""
    client().invoke(FunctionName=function, InvocationType="Event", Payload=json.dumps(payload).encode())
