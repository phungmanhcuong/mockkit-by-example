"""Every function of the return flow as its own IAM role: enough, and one permission too few."""

import json

import pytest
import returns_roles
import roles
from botocore.exceptions import ClientError
from mockkit import sources
from returns_world import ID
from test_returns_claims import approve, ask
from test_returns_services import JOB, count, finished, handed_over, returned, upload

from returns import decide, mail, payment, refund, restock, scan, tell, undo

pytestmark = pytest.mark.mockkit("mocks/world.json", weather="calm")


def do_claims(mockkit, claims, **_):
    body = {"order_id": ID, "qty": 1}
    done = [ask(mockkit, body).status, ask(mockkit, body).status]
    claims(status="REVIEW", refund_cents=1, reasons=[])
    return [*done, approve(mockkit).status] == [201, 200, 200]


def do_scan(mockkit, **_):
    mockkit.invoke(scan.handler, upload())
    return True


def do_decide(mockkit, claims, **_):
    claims(status="OPEN")
    mockkit.invoke(decide.handler, finished())
    claims(status="OPEN", qty=9)
    mockkit.invoke(decide.handler, finished())
    return claims()["status"] == "REJECTED"


def do_refund(mockkit, claims, refunds, monkeypatch, **_):
    claims(status="APPROVED", attempt=1)
    refunds({"status": 200, "json": {"status": "paid"}, "lenient": True})
    job = {"claim": {**JOB, "refund_cents": 1}, "token": "token-1"}
    mockkit.invoke(refund.handler, job)

    def overtaken(reference, cents):
        """The provider's own call is there before the answer: the function has to read the claim again."""
        refund.save(ID, 1, "paid")
        return "paid"

    claims(status="APPROVED", attempt=1)
    monkeypatch.setattr(payment, "refund", overtaken)
    mockkit.invoke(refund.handler, job)
    return True


def do_webhook(claims, provider_calls, **_):
    claims(status="REFUNDING", attempt=1, token="token-1")
    done = [provider_calls("paid"), provider_calls("declined")]
    return done == [204, 204]


def do_restock(mockkit, claims, **_):
    claims(status="REFUNDING", attempt=1)
    mockkit.invoke(restock.handler, JOB)
    mockkit.invoke(restock.handler, {**JOB, "sku": "sofa"})  # again: it has to look at the claim
    return True


def do_undo(mockkit, claims, refunds, **_):
    refunds({"status": 200, "lenient": True}, path=f"/v1/refunds/{ID}.1/cancel")
    claims(status="REFUNDING", attempt=1)
    for step in ("refund", "claim"):
        mockkit.invoke(undo.handler, {"step": step, "reason": "x", "claim": JOB})
    return claims()["status"] == "REVIEW"


def do_tell(mockkit, **_):
    mockkit.invoke(tell.handler, {"kind": "closed", "claim": {**JOB, "refund_cents": 1}})
    return True


def do_mail(mockkit, **_):
    message = json.dumps({"kind": "rejected", "id": ID, "reasons": ["too late"]})
    mockkit.invoke(mail.handler, {"Records": [{"Sns": {"Message": message}}]})
    return True


def do_partner(mockkit, partner_role, **_):
    return handed_over(mockkit, "a") == []


def do_figures(mockkit, **_):
    return count(mockkit, returned(1)) == []


WORK = {name.removeprefix("do_"): fn for name, fn in list(globals().items()) if name.startswith("do_")}

# Not called by our code, so no test here can show that they are enough.
LAMBDA_ITSELF = {
    "logs:CreateLogStream",
    "logs:PutLogEvents",
    "sqs:SendMessage",
    "sqs:ReceiveMessage",
    "sqs:DeleteMessage",
    "sqs:GetQueueAttributes",
    "kinesis:DescribeStream",
    "kinesis:DescribeStreamSummary",
    "kinesis:GetRecords",
    "kinesis:GetShardIterator",
    "kinesis:ListShards",
}
CHECKED_LATER = {
    ("claims", "s3:PutObject"),  # by S3, when the customer uses the link
    ("claims", "s3:ListBucket"),  # turns AccessDenied into NoSuchKey for a missing invoice
    ("scan", "s3:GetObject"),  # by Textract, which reads the file with the caller's permission
    ("scan", "iam:PassRole"),  # by Textract, for the role that tells the topic
}


@pytest.fixture
def attempt(mockkit, machine, textract, provider_calls, claims, refunds, partner_role, monkeypatch):
    given = {
        "monkeypatch": monkeypatch,
        "claims": claims,
        "refunds": refunds,
        "provider_calls": provider_calls,
        "partner_role": partner_role,
    }
    machine.tokens = 1

    def run(function):
        return WORK[function](mockkit=mockkit, **given)

    return run


def as_role(policy, *values, name):
    return pytest.param(*values, id=name, marks=pytest.mark.mockkit(policy=policy))


@pytest.mark.parametrize("function", [as_role(returns_roles.policy(f), f, name=f) for f in WORK])
def test_the_role_is_enough(attempt, function):
    assert attempt(function)


@pytest.mark.parametrize(
    ("function", "action"),
    [
        as_role(roles.change(returns_roles.policy(f), action), f, action, name=f"{f}-without-{action}")
        for f in WORK
        for statement in returns_roles.policy(f)["Statement"]
        for action in roles.actions(statement)
        if action not in LAMBDA_ITSELF and (f, action) not in CHECKED_LATER
    ],
)
def test_no_permission_is_there_for_nothing(attempt, caplog, capsys, function, action):
    try:
        done, error = attempt(function), ""
    except ClientError as e:
        done, error = False, str(e)
    assert not done
    said = (error + caplog.text + capsys.readouterr().out).lower()
    assert f"not authorized to perform: {action}".lower() in said


def test_every_function_of_terraform_is_in_the_table():
    assert set(WORK) == {p.name.split(".")[0] for p in returns_roles.POLICIES.glob("*.tftpl")}


@pytest.mark.mockkit(policy=returns_roles.policy("webhook"))
def test_the_door_to_the_internet_opens_nothing_else(mockkit):
    """The webhook is the only function strangers can reach. It cannot read orders, pay, or start a refund."""
    import boto3

    calls = [
        lambda: boto3.client("dynamodb").scan(TableName="orders"),
        lambda: boto3.client("secretsmanager").get_secret_value(SecretId="payment-key"),
        lambda: boto3.client("stepfunctions").start_execution(
            stateMachineArn="arn:aws:states:us-east-1:123456789012:stateMachine:refund", name="x", input="{}"
        ),
    ]
    for call in calls:
        with mockkit.as_role(), pytest.raises(ClientError, match="not authorized to perform"):
            call()


@pytest.mark.mockkit(policy=returns_roles.policy("claims"))
def test_an_invoice_event_is_no_receipt(mockkit):
    """The claims function may read invoices, and nothing else of the documents bucket."""
    import boto3

    assert sources.s3("ObjectCreated:Put", "documents", "reports/x.json")
    with mockkit.as_role(), pytest.raises(ClientError, match="s3:GetObject"):
        boto3.client("s3").get_object(Bucket="documents", Key="reports/2026-12-23.json")
