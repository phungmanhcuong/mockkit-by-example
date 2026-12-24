"""A large file, a batch that is done in part, and a function that is not finished when its time is up."""

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/prices.json")


def rows(count):
    return "".join(f"s-{n:04};Kettle {n};{100 + n}\n" for n in range(count))


@pytest.fixture
def upload():
    def put(body, key="in/prices.csv"):
        body = body if isinstance(body, bytes) else body.encode()
        return boto3.client("s3").put_object(Bucket="prices", Key=key, Body=body)["ETag"].strip('"')

    return put


@pytest.fixture
def arrives(story, app, role, upload):
    """`arrives(text)`: a file comes and S3 calls the function. `long`: the function calls itself, too."""

    def file(body, key="in/prices.csv", long=False):
        same = {"function_name": "importer", "policy": role(), "timeout": 300}
        story.on("s3:prices/in/", "the prices are read", app.handler, **same)
        if long:
            story.on("lambda:importer", "the rest is read", app.handler, **same)
        story.when("a price list arrives", upload, body, key)

    return file


@pytest.fixture
def slow(app, mockkit):
    """Each batch takes so many seconds."""

    def seconds(count):
        write = app.write
        app.write = lambda items: (write(items), mockkit.clock.advance(seconds=count if items else 0))[0]

    return seconds


@pytest.fixture
def rest():
    """The event of a file from byte 0 on, as the function sends it to itself."""

    def event(etag, **more):
        job = {"bucket": "prices", "key": "in/prices.csv", "etag": etag, "at": 0, "part": 0, "rows": 0}
        return {"job": {**job, **more}}

    return event


def test_a_small_file(run, upload, rest, mockkit):
    etag = upload("sku;name;cents\nkettle;Kettle, red;4200\nteapot;Teapot;1900\n")
    assert run(rest(etag)) == [{"key": "in/prices.csv", "rows": 2, "bad": 0, "done": True}]
    assert mockkit.items("prices") == [
        {"pk": "kettle", "name": "Kettle, red", "cents": 4_200},
        {"pk": "teapot", "name": "Teapot", "cents": 1_900},
    ]


def test_a_file_too_long_for_one_run(arrives, slow, mockkit):
    """130 rows, 25 in a batch of 100 seconds, 300 seconds for each run: the function calls itself."""
    slow(100)
    arrives(rows(130), long=True)
    assert [i["cents"] for i in sorted(mockkit.items("prices"), key=lambda i: i["pk"])] == list(
        range(100, 230)
    )
    assert mockkit.verify("lambda.Invoke", at_least=1)


def test_the_next_run_goes_on_at_the_right_byte(run, upload, rest, slow, mockkit):
    """Umlauts take two bytes: a function that counts characters would start in the middle of a row."""
    slow(290)
    etag = upload("".join(f"s-{n:02};Käännchen;{100 + n}\n" for n in range(40)))
    assert run(rest(etag), timeout=300)[0]["done"] is False
    (call,) = mockkit.verify("lambda.Invoke")
    job = call.request["Payload"]["job"]
    assert (job["at"], job["part"], job["rows"]) == (25 * len("s-00;Käännchen;100\n".encode()), 1, 25)
    assert run({"job": job}, timeout=300) == [{"key": "in/prices.csv", "rows": 40, "bad": 0, "done": True}]
    assert len(mockkit.items("prices")) == 40


@pytest.mark.mockkit(weather="calm")  # the test itself makes the bad weather
def test_dynamodb_takes_only_some(run, upload, rest, mockkit):
    """The answer is a 200, and two items are not written. Who does not look loses them."""
    left = [{"PutRequest": {"Item": {"pk": f"s-000{n}", "name": "Kettle", "cents": 100}}} for n in (3, 4)]
    answer = {"UnprocessedItems": {"prices": left}}
    entry = {
        "service": "dynamodb",
        "operation": "BatchWriteItem",
        "plain": True,
        "response": answer,
        "times": 1,
    }
    mockkit.load_doc({"aws": [entry]})
    run(rest(upload(rows(5))))
    assert [i["pk"] for i in mockkit.items("prices")] == ["s-0003", "s-0004"]  # what the second call wrote


def test_dynamodb_stays_busy(run, upload, rest, app, mockkit, monkeypatch):
    """It waits longer each time, then gives up with an error, so that Lambda tries again later."""
    waits = []
    monkeypatch.setattr(app.time, "sleep", waits.append)
    mockkit.answer("dynamodb.BatchWriteItem", lambda request: {"UnprocessedItems": request["RequestItems"]})
    with pytest.raises(RuntimeError, match="5 items left"):
        run(rest(upload(rows(5))))
    assert waits == sorted(waits)
    assert sum(waits) > 3


def test_bad_rows_do_not_stop_the_good_ones(arrives, mockkit):
    bad = b"teapot;Teapot\ncup;Cup;free\n;Nameless;5\nmug;M\xfcg;700\nspoon;Spoon;0\n"
    arrives(b"kettle;Kettle;4200\n" + bad + b"pot;Pot;900")
    assert [i["pk"] for i in mockkit.items("prices")] == ["kettle", "pot"]
    answer = boto3.client("s3").get_object(Bucket="prices", Key="rejected/in/prices.csv.0.csv")
    assert [line.split(";")[-1] for line in answer["Body"].read().decode().splitlines()] == [
        "2 cells instead of 3",
        "not a price: free",
        "no sku",
        "not UTF-8",
        "not a price: 0",
    ]


def test_the_same_sku_twice_in_one_batch(arrives, mockkit):
    """DynamoDB would refuse the whole batch. The last row counts."""
    arrives("kettle;Old;1\nkettle;New;2\n")
    assert [i["name"] for i in mockkit.items("prices")] == ["New"]


def test_a_file_from_excel(arrives, mockkit):
    """An invisible mark at the start, and Windows line ends."""
    arrives("﻿sku;name;cents\r\nkettle;Kettle;4200\r\n")
    assert mockkit.items("prices") == [{"pk": "kettle", "name": "Kettle", "cents": 4_200}]
    assert list(mockkit.objects("prices")) == ["in/prices.csv"]  # the header is not taken for a bad row


@pytest.mark.parametrize("key", ["in/price list.csv", "in/preise+tee.csv", "in/größe.csv"])
def test_a_name_that_s3_writes_differently_in_the_event(arrives, mockkit, key):
    arrives("kettle;Kettle;4200\n", key)
    assert len(mockkit.items("prices")) == 1


def test_an_empty_file(run, upload, rest):
    assert run(rest(upload("")))[0]["done"] is True


def test_the_file_is_replaced_halfway(run, upload, rest, slow, mockkit):
    """The rest of the old file and the start of the new one do not belong together."""
    slow(290)
    run(rest(upload(rows(40))), timeout=300)
    (call,) = mockkit.verify("lambda.Invoke")
    upload("mug;Mug;700\n")
    assert run(call.request["Payload"]) == [{"key": "in/prices.csv", "rows": 25, "bad": 0, "done": False}]
    assert len(mockkit.items("prices")) == 25


@pytest.mark.mockkit(weather="rough")
def test_on_a_bad_day(arrives, slow, mockkit):
    """Events twice, throttling, batches done in part: the table is the same."""
    slow(100)
    arrives(rows(130), long=True)
    assert len(mockkit.items("prices")) == 130


def test_the_role_fits(run, upload, rest, slow, to_spare):
    slow(290)
    run(rest(upload("x\n" + rows(40))), timeout=300)
    assert to_spare() == []
