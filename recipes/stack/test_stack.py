"""A custom resource of CloudFormation: it must always answer, and must not delete anything else."""

import json

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/bucket.json", weather="calm")

MINE = "emptied-with-the-stack:uploads"


@pytest.fixture(autouse=True)
def quick(app, monkeypatch):
    monkeypatch.setattr(app.time, "sleep", lambda seconds: None)


@pytest.fixture
def files():
    """Three files, one of them changed and one deleted: with versions, all of it is still there."""
    s3 = boto3.client("s3")
    s3.put_bucket_versioning(Bucket="uploads", VersioningConfiguration={"Status": "Enabled"})
    for key in ("a.txt", "b.txt", "a b/ü.txt", "a.txt"):
        s3.put_object(Bucket="uploads", Key=key, Body=b"x")
    s3.delete_object(Bucket="uploads", Key="b.txt")


def left():
    found = boto3.client("s3").list_object_versions(Bucket="uploads")
    return len(found.get("Versions", [])) + len(found.get("DeleteMarkers", []))


@pytest.fixture
def cloudformation(mockkit, run):
    """`cloudformation("Delete", MINE)`: the event is sent, and the answers are returned."""

    def send(kind, resource=None, bucket="uploads", answers=({"status": 200},), **more):
        stubs = [{"method": "PUT", "path": "/answer", "lenient": True, **a} for a in answers]
        mockkit.load_doc({"http": stubs})
        event = {
            "RequestType": kind,
            "ResponseURL": f"{mockkit.url}/answer?X-Amz-Signature=abc",
            "StackId": "arn:aws:cloudformation:us-east-1:123456789012:stack/shop/1",
            "RequestId": "r-1",
            "LogicalResourceId": "Cleaner",
            "ResourceProperties": {"Bucket": bucket},
        }
        run({**event, **({"PhysicalResourceId": resource} if resource else {})}, **more)
        return [
            (c["json"]["Status"], c["json"]["PhysicalResourceId"], c["json"]["Reason"])
            for c in mockkit.http.calls
        ]

    return send


def test_a_create(cloudformation):
    assert cloudformation("Create") == [("SUCCESS", MINE, "done")]


def test_a_delete_takes_every_version(cloudformation, files):
    assert left() == 5
    assert cloudformation("Delete", MINE) == [("SUCCESS", MINE, "done")]
    assert left() == 0


@pytest.mark.parametrize("resource", ["create-failed", "emptied-with-the-stack:another", "uploads"])
def test_a_delete_after_a_create_that_failed(cloudformation, files, resource):
    """CloudFormation cleans up after a failed create, too. That bucket was never ours, so its files stay."""
    assert cloudformation("Delete", resource) == [("SUCCESS", resource, "done")]
    assert left() == 5


def test_a_bucket_that_is_not_there(cloudformation):
    """The answer needs an id also when nothing was made. Without one, the clean-up fails as well."""
    ((status, resource, reason),) = cloudformation("Create", bucket="nowhere")
    assert (status, resource) == ("FAILED", "create-failed")
    assert "ClientError" in reason


def test_an_update_to_another_bucket(cloudformation, files):
    """A new id makes CloudFormation send a delete for the old one. The update itself deletes nothing."""
    boto3.client("s3").create_bucket(Bucket="uploads-2")
    policy = {
        "Statement": [{"Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::uploads-2"}]
    }
    answers = cloudformation("Update", MINE, "uploads-2", policy={"Version": "2012-10-17", **policy})
    assert answers == [("SUCCESS", "emptied-with-the-stack:uploads-2", "done")]
    assert left() == 5


def test_the_bucket_is_gone_already(cloudformation):
    boto3.client("s3").delete_bucket(Bucket="uploads")
    assert cloudformation("Delete", MINE)[0][0] == "SUCCESS"


def test_some_files_cannot_be_deleted(cloudformation, files, mockkit):
    """S3 answers 200 and lists them. Who does not look says SUCCESS, and the bucket is not empty."""
    errors = [{"Key": "a.txt", "Code": "AccessDenied", "Message": "locked"}]
    mockkit.load_doc(
        {"aws": [{"service": "s3", "operation": "DeleteObjects", "response": {"Errors": errors}}]}
    )
    ((status, _, reason),) = cloudformation("Delete", MINE)
    assert (status, reason) == ("FAILED", "RuntimeError: 1 files stay, the first is a.txt: AccessDenied")


@pytest.fixture
def slow(mockkit):
    """Each page of the list takes 50 seconds and holds one file. moto would give all of them at once."""

    def pages(count):
        for n in range(count):
            page = {"Versions": [{"Key": f"{n}.txt", "VersionId": f"v-{n}"}], "IsTruncated": n < count - 1}
            more = {"NextKeyMarker": f"{n}.txt", "NextVersionIdMarker": f"v-{n}"} if n < count - 1 else {}
            entry = {"service": "s3", "operation": "ListObjectVersions", "times": 1}
            mockkit.load_doc({"aws": [{**entry, "response": {**page, **more}}]})

        def delete(request):
            mockkit.clock.advance(seconds=50)
            return {}

        mockkit.answer("s3.DeleteObjects", delete, lenient=True)

    return pages


def test_too_many_files_for_one_run(cloudformation, slow, mockkit):
    """No answer yet, or CloudFormation would delete a bucket that is not empty."""
    slow(1)
    mockkit.answer("lambda.Invoke", lambda request: {"StatusCode": 202}, times=1)
    assert cloudformation("Delete", MINE, timeout=60) == []
    (call,) = mockkit.verify("lambda.Invoke")
    assert call.request["Payload"]["Runs"] == 2
    assert call.request["InvocationType"] == "Event"


def test_it_does_not_call_itself_for_ever(cloudformation, slow, app):
    slow(1)
    app.MAX_RUNS = 1
    assert cloudformation("Delete", MINE, timeout=60)[0][::2] == (
        "FAILED",
        "RuntimeError: not empty after 1 runs",
    )


def test_the_answer_needs_three_tries(cloudformation):
    answers = ({"status": 503, "times": 1}, {"fault": "connection_reset", "times": 1}, {"status": 200})
    assert [status for status, *_ in cloudformation("Create", answers=answers)] == ["SUCCESS"] * 3


def test_nobody_takes_the_answer(cloudformation):
    """An error at last: Lambda sends the event again after a minute, and once more after two."""
    with pytest.raises(RuntimeError, match="did not take the answer"):
        cloudformation("Create", answers=({"status": 503},))


def test_a_long_reason_is_cut(cloudformation, mockkit):
    """An answer over 4096 bytes is ignored."""
    error = {"code": "AccessDenied", "message": "x" * 9_000}
    mockkit.load_doc({"aws": [{"service": "s3", "operation": "HeadBucket", "error": error}]})
    cloudformation("Create")
    assert len(json.dumps(mockkit.http.calls[0]["json"])) < 4_096


def test_a_permission_is_missing(cloudformation, files, role):
    """Also then there is an answer, and it says what to put right."""
    ((status, _, reason),) = cloudformation("Delete", MINE, policy=role(without="s3:ListBucketVersions"))
    assert status == "FAILED"
    assert "s3:ListBucketVersions" in reason


def test_the_role_fits(cloudformation, slow, files, mockkit, to_spare):
    mockkit.answer("lambda.Invoke", lambda request: {"StatusCode": 202}, times=1)
    cloudformation("Create")
    slow(1)
    cloudformation("Delete", MINE, timeout=60)
    assert to_spare() == []
