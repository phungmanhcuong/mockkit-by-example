"""What all recipes share. A recipe is a folder: app.py (the function), role.json (its role), tests, mocks."""

import importlib
import json

import boto3
import pytest


@pytest.fixture(autouse=True)
def app(request, mockkit):
    """The recipe's app.py, loaded anew: nothing is in memory yet, as in a new Lambda environment."""
    return importlib.reload(importlib.import_module(f"{request.path.parent.name}.app"))


@pytest.fixture
def role(request):
    """The role of the recipe's function. `role(without="s3:GetObject")` lacks one action."""
    policy = json.loads((request.path.parent / "role.json").read_text(encoding="utf-8"))

    def build(without=None):
        assert without is None or any(without in s["Action"] for s in policy["Statement"])
        kept = [{**s, "Action": [a for a in s["Action"] if a != without]} for s in policy["Statement"]]
        return {**policy, "Statement": [s for s in kept if s["Action"]]}

    return build


@pytest.fixture
def run(app, mockkit, request, role):
    """`run(event)` calls the function as Lambda does: with a context, its variables and its own role."""

    def call(event, **more):
        more = {"function_name": request.path.parent.name, "policy": role(), "timeout": 30, **more}
        return mockkit.invoke(app.handler, event, **more)

    return call


@pytest.fixture
def to_spare(mockkit):
    """What the role allows and the test did not need. Lambda itself writes the logs and reads the queue."""
    lambdas_own = ("logs:", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "dynamodb:")

    def names(*, stream=False):
        found = [line.split(": ")[1].split()[0] for line in mockkit.unused_permissions()]
        own = lambdas_own if stream else lambdas_own[:-1]
        return [name for name in found if not name.startswith(own)]

    return names


@pytest.fixture
def table():
    """`table("orders")`: a boto3 table, to look at what the function left behind."""
    return lambda name: boto3.resource("dynamodb").Table(name)
