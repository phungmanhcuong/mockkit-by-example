"""Each function works as its own IAM role: with every permission it needs, and with one of them missing.

The roles are the policy files that Terraform deploys (roles.py). mockkit refuses what a role does not
allow, with the error AWS would send, before a stub or moto answers.
"""

import json

import boto3
import pytest
import roles
from botocore.exceptions import ClientError
from mockkit import sources
from mockkit.sources import Change

from orders import announce, api, invoice, mail, report, worker

# calm: in this file only the role changes from test to test
pytestmark = pytest.mark.mockkit("mocks/permissions/world.json", weather="calm")

# --- the work of each function; True when it is done


def take_and_show_an_order(mockkit):
    body = {"sku": "kettle", "qty": 1}
    new = mockkit.invoke(api.handler, sources.http_api("POST", "/orders", json=body, route="POST /orders"))
    old = mockkit.invoke(api.handler, sources.http_api("GET", "/orders/o-1", route="GET /orders/{id}"))
    return (new.status, old.status) == (201, 200)


def ship_an_order(mockkit):
    record = {"messageId": "m-1", "eventSource": "aws:sqs", "body": json.dumps({"order_id": "o-1"})}
    return mockkit.invoke(worker.handler, {"Records": [record]}) == {"batchItemFailures": []}


def announce_an_order(mockkit):
    old = {"pk": "o-1", "sku": "kettle", "qty": 2, "status": "NEW"}
    event = sources.dynamodb_stream("orders", Change(old, {**old, "status": "SHIPPED", "label": "L-77"}))
    return mockkit.invoke(announce.handler, event) == {"batchItemFailures": []}


def write_an_invoice(mockkit):
    mockkit.invoke(invoice.handler, {"detail": {"id": "o-1", "sku": "kettle", "qty": 2, "label": "L-77"}})
    return True


def mail_an_invoice(mockkit):
    mockkit.invoke(mail.handler, sources.s3("ObjectCreated:Put", "documents", "invoices/o-2.json"))
    return True


def count_the_orders(mockkit):
    return mockkit.invoke(report.handler, {"time": "2026-12-23T17:00:00Z"}) == {"NEW": 1, "SHIPPED": 1}


WORK = {
    "api": take_and_show_an_order,
    "worker": ship_an_order,
    "announce": announce_an_order,
    "invoice": write_an_invoice,
    "mail": mail_an_invoice,
    "report": count_the_orders,
}

# Lambda itself uses these, not our code: it reads the queue and the stream, writes logs, reports failures.
# No test here can show that they are enough.
USED_BY_LAMBDA = {
    "api": {"logs:CreateLogStream", "logs:PutLogEvents"},
    "worker": {
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
    },
    "announce": {
        "dynamodb:DescribeStream",
        "dynamodb:GetRecords",
        "dynamodb:GetShardIterator",
        "dynamodb:ListStreams",
        "sqs:SendMessage",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
    },
} | dict.fromkeys(
    ("invoice", "mail", "report"), {"sqs:SendMessage", "logs:CreateLogStream", "logs:PutLogEvents"}
)


def as_role(policy, *values, name):
    return pytest.param(*values, id=name, marks=pytest.mark.mockkit(policy=policy))


# --- enough, and one too few


@pytest.mark.parametrize("function", [as_role(roles.policy(f), f, name=f) for f in WORK])
def test_the_role_is_enough(mockkit, function):
    assert WORK[function](mockkit)


@pytest.mark.parametrize(
    ("function", "action"),
    [
        as_role(roles.change(roles.policy(f), action), f, action, name=f"{f}-without-{action}")
        for f in WORK
        for statement in roles.policy(f)["Statement"]
        for action in roles.actions(statement)
        if action not in USED_BY_LAMBDA[f]
    ],
)
def test_no_permission_is_there_for_nothing(mockkit, caplog, function, action):
    """Read from the policy files: a permission added there without code that needs it fails here."""
    try:
        done = WORK[function](mockkit)
        error = caplog.text  # the worker logs the error and gives the message back
    except ClientError as e:
        done, error = False, str(e)
    assert not done
    assert f"not authorized to perform: {action}".lower() in error.lower()


# --- the right action, and still refused


@pytest.mark.mockkit(
    policy=roles.change(roles.policy("invoice"), "s3:PutObject", "arn:aws:s3:::documents/reports/*")
)
def test_the_right_action_on_the_wrong_folder(mockkit):
    with pytest.raises(ClientError, match=r"s3:PutObject on resource: .*documents/invoices/o-1\.json"):
        write_an_invoice(mockkit)


FROZEN = {"Effect": "Deny", "Action": "s3:PutObject", "Resource": "arn:aws:s3:::documents/*"}


@pytest.mark.mockkit(
    policy={"Version": "2012-10-17", "Statement": [*roles.policy("invoice")["Statement"], FROZEN]}
)
def test_a_deny_wins_over_an_allow(mockkit):
    """The role still allows the write; one more statement forbids it."""
    with pytest.raises(ClientError, match="explicit deny"):
        write_an_invoice(mockkit)


@pytest.mark.parametrize(
    ("action", "call"),
    [
        as_role(roles.policy(role), action, call, name=f"{role}-{action}")
        for role, action, call in [
            (
                "api",
                "dynamodb:DeleteItem",
                lambda: boto3.client("dynamodb").delete_item(TableName="orders", Key={"pk": {"S": "o-1"}}),
            ),
            ("worker", "dynamodb:Scan", lambda: boto3.client("dynamodb").scan(TableName="orders")),
            (
                "invoice",
                "dynamodb:PutItem",
                lambda: boto3.client("dynamodb").put_item(TableName="prices", Item={"pk": {"S": "kettle"}}),
            ),
            (
                "invoice",
                "s3:PutObject",
                lambda: boto3.client("s3").put_object(Bucket="documents", Key="reports/x.json", Body=b""),
            ),
            (
                "mail",
                "s3:PutObject",
                lambda: boto3.client("s3").put_object(Bucket="documents", Key="invoices/o-2.json", Body=b""),
            ),
            (
                "report",
                "s3:GetObject",
                lambda: boto3.client("s3").get_object(Bucket="documents", Key="invoices/o-2.json"),
            ),
        ]
    ],
)
def test_the_role_cannot_do_the_work_of_another(mockkit, action, call):
    """`as_role`: the test itself makes one call as the role, without any function."""
    with mockkit.as_role(), pytest.raises(ClientError, match=f"not authorized to perform: {action}"):
        call()


# --- what a missing permission leaves behind


@pytest.mark.mockkit(policy=roles.change(roles.policy("api"), "sqs:SendMessage"))
def test_an_order_is_saved_though_the_api_may_not_send(mockkit):
    """The customer gets an error, and the order is there: a repeat with the same key can finish the work."""
    with pytest.raises(ClientError, match="(?i)sqs:SendMessage"):
        take_and_show_an_order(mockkit)
    assert boto3.client("dynamodb").scan(TableName="orders")["Count"] == 3


@pytest.mark.mockkit(policy=roles.change(roles.policy("worker"), "dynamodb:UpdateItem"))
def test_a_label_is_bought_and_not_saved(mockkit):
    """The worst one: each delivery asks for a label again. All send the same key, so that the carrier can see
    it is one order."""
    assert not ship_an_order(mockkit)
    assert not ship_an_order(mockkit)
    calls = mockkit.verify("POST /v1/labels", times=2)
    assert {c.request["headers"]["idempotency-key"] for c in calls} == {"o-1"}
    order = boto3.resource("dynamodb").Table("orders").get_item(Key={"pk": "o-1"})["Item"]
    assert order["status"] == "NEW"


@pytest.mark.mockkit(policy=roles.change(roles.policy("mail"), "ses:SendEmail"))
def test_an_invoice_can_still_be_mailed_later(mockkit):
    """The mark `mailed` is taken back, so the mail goes out once the role is repaired."""
    with pytest.raises(ClientError, match="ses:SendEmail"):
        mail_an_invoice(mockkit)
    order = boto3.resource("dynamodb").Table("orders").get_item(Key={"pk": "o-2"})["Item"]
    assert "mailed" not in order
