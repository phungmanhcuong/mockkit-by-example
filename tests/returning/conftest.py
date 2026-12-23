"""What the tests of the return flow share: fakes of Textract, KMS, STS, the provider, the workflow."""

import base64
import hashlib
import hmac
import itertools
import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from machine import Machine, aws_error
from mockkit import sources
from returns_world import ID, KEY

from returns import partner, payment, refund, restock, tell, undo, webhook


@pytest.fixture
def staff():
    """`staff()`: what waits in the queue of the staff. Not in a module of its own: mockkit takes calls from
    other files for those of the code, which has no right to read this queue."""

    def waiting():
        sqs = boto3.client("sqs")
        url = sqs.get_queue_url(QueueName="staff")["QueueUrl"]
        found = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
        return [json.loads(m["Body"]) for m in found]

    return waiting


@pytest.fixture(autouse=True)
def today(request):
    """mockkit's clock starts in 1970, but moto dates its files today: let both have the same day."""
    if "mockkit" in request.fixturenames:
        request.getfixturevalue("mockkit").clock.set(datetime.now(UTC))


@pytest.fixture(autouse=True)
def stream(request):
    """Kinesis takes every record and numbers it."""
    if "mockkit" in request.fixturenames:
        numbers = itertools.count(1)

        def put(record):
            return {"ShardId": "shardId-000000000000", "SequenceNumber": str(next(numbers))}

        request.getfixturevalue("mockkit").answer("kinesis.PutRecord", put, lenient=True)


@pytest.fixture(autouse=True)
def new_lambda_environments():
    payment._key.cache_clear()
    partner._session.clear()


@pytest.fixture
def machine(mockkit):
    functions = {
        "refund": refund.handler,
        "restock": restock.handler,
        "undo": undo.handler,
        "tell": tell.handler,
    }
    return Machine(mockkit, functions)


@pytest.fixture
def claims(mockkit):
    """`claims()` reads the claim; `claims(status=..., ...)` writes one that has come so far."""

    def claim(claim_id=ID, **values):
        table = boto3.resource("dynamodb").Table("claims")
        if values:
            now = int(datetime.now(UTC).timestamp())
            base = {"id": claim_id, "sku": "kettle", "qty": 1, "bought_qty": 2, "total_cents": 8400}
            times = {"bought_at": now - 86400, "claimed_at": now, "attempt": 0}
            table.put_item(Item={**base, **times, **values})
        return table.get_item(Key={"id": claim_id}).get("Item")

    return claim


@pytest.fixture
def approved(claims):
    """A claim whose workflow may start, and the input of that workflow."""
    claims(status="APPROVED", attempt=1, refund_cents=4200, reasons=[])
    return {
        "id": ID,
        "attempt": 1,
        "sku": "kettle",
        "qty": 1,
        "refund_cents": 4200,
        "reference": f"{ID}.1",
    }


@pytest.fixture
def workflow(machine, approved):
    """The workflow of that claim, started but not run yet."""
    boto3.client("stepfunctions").start_execution(
        stateMachineArn="arn:aws:states:us-east-1:123456789012:stateMachine:refund",
        name=approved["reference"],
        input=json.dumps(approved),
    )
    return machine.executions[approved["reference"]]


@pytest.fixture
def kms(mockkit):
    """KMS with our key: it really computes the HMAC."""

    def verify(request):
        message, mac = (base64.b64decode(request[k]) for k in ("Message", "Mac"))
        if mac != hmac.new(KEY, message, hashlib.sha256).digest():
            raise aws_error("kms", "KMSInvalidMacException", "VerifyMac")
        return {"KeyId": request["KeyId"], "MacValid": True, "MacAlgorithm": "HMAC_SHA_256"}

    mockkit.answer("kms.VerifyMac", verify, lenient=True)


@pytest.fixture
def provider_calls(mockkit, kms):
    """The payment provider calls our webhook; the status it gets."""

    def call(status, reference=f"{ID}.1", *, body=None, age=0, key=KEY, header=None):
        body = body or json.dumps({"id": "evt-1", "reference": reference, "status": status})
        at = int(mockkit.clock.now().timestamp()) - age
        mac = hmac.new(key, f"{at}.{body}".encode(), hashlib.sha256).hexdigest()
        event = sources.http_api(
            "POST",
            "/payments/events",
            body=body,
            route="POST /payments/events",
            headers={"payment-signature": header if header is not None else f"t={at},v1={mac}"},
            clock=mockkit.clock,
        )
        return mockkit.invoke(webhook.handler, event).status

    return call


@pytest.fixture
def refunds(mockkit):
    """`refunds({...}, {...})`: the provider's answers to POST /v1/refunds, one after the other."""

    def answers(*given, path="/v1/refunds"):
        mockkit.http.add([{"method": "POST", "path": path, **a, "times": 1} for a in given])

    return answers


@pytest.fixture
def partner_role(mockkit):
    """STS gives credentials for the partner's role. They are valid for an hour, or for `minutes`."""
    given = {"minutes": 60, "count": 0}

    def assume(request):
        assert (request["RoleArn"], request["ExternalId"]) == (
            "arn:aws:iam::111122223333:role/returns-in",
            "shop-7",
        )
        given["count"] += 1
        return {
            "Credentials": {
                "AccessKeyId": f"ASIAPARTNER{given['count']:05}",
                "SecretAccessKey": "secret",
                "SessionToken": f"session-{given['count']}",
                "Expiration": datetime.now(UTC) + timedelta(minutes=given["minutes"]),
            }
        }

    mockkit.answer("sts.AssumeRole", assume, lenient=True)
    return given


@pytest.fixture
def textract(mockkit):
    """Reads what the test puts into `lines`, three blocks to a page, and tells the topic when asked to."""
    return Textract(mockkit)


class Textract:
    def __init__(self, mockkit):
        self.lines = [
            ("KETTLES & CO", 99.0),
            (f"Order: {ID}", 98.0),
            ("Total: 84.00", 97.0),
            ("Thank you", 40.0),
        ]
        self.jobs = {}
        mockkit.answer("textract.StartDocumentTextDetection", lambda r: self._start(r), lenient=True)
        mockkit.answer("textract.GetDocumentTextDetection", lambda r: self._get(r), lenient=True)

    def _start(self, request):
        job = self.jobs.setdefault(
            request["ClientRequestToken"], {"id": f"job-{len(self.jobs) + 1}", **request}
        )
        return {"JobId": job["id"]}

    def _get(self, request):
        blocks = [{"BlockType": "PAGE", "Id": "0"}]
        blocks += [{"BlockType": "LINE", "Id": t, "Text": t, "Confidence": c} for t, c in self.lines]
        at = int(request.get("NextToken", 0))
        more = {"NextToken": str(at + 3)} if at + 3 < len(blocks) else {}
        return {"JobStatus": "SUCCEEDED", "Blocks": blocks[at : at + 3], **more}

    def done(self, status="SUCCEEDED"):
        """All jobs are finished: the messages Textract sends to the topic."""
        for job in self.jobs.values():
            place = job["DocumentLocation"]["S3Object"]
            message = {
                "JobId": job["id"],
                "Status": status,
                "API": "StartDocumentTextDetection",
                "JobTag": job["JobTag"],
                "Timestamp": 1797985436547,
                "DocumentLocation": {"S3ObjectName": place["Name"], "S3Bucket": place["Bucket"]},
            }
            topic = job["NotificationChannel"]["SNSTopicArn"]
            boto3.client("sns").publish(TopicArn=topic, Message=json.dumps(message))
