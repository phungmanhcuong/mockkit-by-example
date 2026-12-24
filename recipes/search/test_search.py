"""A table's stream and a search index: what is refused, what comes again, and what must not stop the rest."""

import pytest
from mockkit import opensearch as osk
from mockkit import sources
from mockkit.sources import Change

pytestmark = pytest.mark.mockkit("mocks/shop.json", weather="calm")


def product(sku="kettle", version=1, **more):
    return {"pk": sku, "name": sku.title(), "cents": 4_200, "version": version, **more}


@pytest.fixture
def index(mockkit):
    """`index(errors={"mug": ...}, times=1)`: OpenSearch takes a bulk request; the named documents fail."""

    def stub(errors=None, **more):
        entry = {"method": "POST", "path": "/_bulk", **more}
        if errors:
            entry["bulk_errors"] = [{"id": name, **answer} for name, answer in errors.items()]
        mockkit.load_doc({"http": [entry]})

    return stub


@pytest.fixture
def follow(story, app, role):
    """The function follows the stream of the table, as its event source mapping says."""

    def on(**more):
        options = {
            "function_name": "search",
            "policy": role(),
            "report_batch_item_failures": True,
            "timeout": 30,
        }
        story.on("dynamodb:products", "the index follows", app.handler, **{**options, **more})

    return on


@pytest.fixture
def sent(mockkit):
    """The lines of each bulk request."""
    return lambda: [call["ndjson"] for call in mockkit.http.calls]


BUSY = {"status": 429, "error": osk.error("rejected_execution_exception", "queue is full", 429)["error"]}
WRONG = {
    "status": 400,
    "error": osk.error("mapper_parsing_exception", "failed to parse [cents]", 400)["error"],
}
OLD = {"status": 409, "error": osk.error("version_conflict_engine_exception", "not newer", 409)["error"]}


def test_a_product_is_written_changed_and_deleted(story, table, index, follow, sent):
    index()
    follow()

    def changes():
        table("products").put_item(Item=product(tags={"red", "new"}))
        table("products").put_item(Item=product(version=2, cents=3_900))
        table("products").delete_item(Key={"pk": "kettle"})

    story.when("a product is sold out", changes)
    (lines,) = sent()
    where = {"_index": "products", "_id": "kettle", "version_type": "external"}
    assert lines == [
        {"index": {**where, "version": 1}},
        {"name": "Kettle", "cents": 4_200, "tags": ["new", "red"]},
        {"index": {**where, "version": 2}},
        {"name": "Kettle", "cents": 3_900, "tags": []},
        {"delete": {**where, "version": 3}},
    ]


@pytest.fixture
def batch(run):
    def send(*items):
        return run(sources.dynamodb_stream("products", *(Change(new=item) for item in items)))

    return send


def sequence_numbers(*items):
    records = sources.dynamodb_stream("products", *(Change(new=item) for item in items))["Records"]
    return [r["dynamodb"]["SequenceNumber"] for r in records]


def test_something_newer_is_in_the_index(batch, index, mockkit):
    """A record that came twice, or late. That is no error, and trying again would never help."""
    index(errors={"kettle": OLD})
    assert batch(product(), product("mug")) == {"batchItemFailures": []}
    assert mockkit.messages("rejected") == []


def test_one_record_can_never_work(batch, index, mockkit):
    """It is written down for a person. Else the stream stands still until the record is a day old."""
    index(errors={"mug": WRONG})
    assert batch(product(), product("mug"), product("pot")) == {"batchItemFailures": []}
    (note,) = mockkit.messages("rejected")
    assert (note["keys"], note["error"]["type"]) == ({"pk": {"S": "mug"}}, "mapper_parsing_exception")


def test_opensearch_is_busy_from_the_second_record_on(batch, index, mockkit):
    """The answer is a 200. The function names the first record that has to come again."""
    items = [product(), product("mug"), product("pot")]
    index(errors={"mug": BUSY, "pot": BUSY})
    assert batch(*items) == {"batchItemFailures": [{"itemIdentifier": sequence_numbers(*items)[1]}]}
    assert mockkit.messages("rejected") == []


def test_what_comes_again_starts_at_the_failed_record(story, table, index, follow, sent):
    index(errors={"mug": BUSY}, times=1)
    index()
    follow()

    def three():
        for name in ("kettle", "mug", "pot"):
            table("products").put_item(Item=product(name))

    story.when("three products are new", three)
    ids = [[line["index"]["_id"] for line in lines if "index" in line] for lines in sent()]
    assert ids == [["kettle", "mug", "pot"], ["mug", "pot"]]


@pytest.mark.parametrize("answer", [{"status": 503, "text": "busy"}, {"fault": "connection_reset"}])
def test_opensearch_cannot_be_reached(story, table, index, follow, sent, answer):
    """The error goes to Lambda, which brings the same records again."""
    index(times=1, **answer)
    index()
    follow()
    story.when("a product is new", lambda: table("products").put_item(Item=product()))
    assert len(sent()) == 2


def test_the_request_is_signed_for_the_right_service(run, app, monkeypatch):
    """`require_sigv4` in the mock file refuses all others. This looks at what the function sends."""
    seen = {}
    monkeypatch.setattr(
        app, "http", lambda: type("Http", (), {"request": lambda self, *a, **k: seen.update(k)})()
    )
    with pytest.raises(AttributeError):
        run(sources.dynamodb_stream("products", Change(new=product())))
    assert "Credential=" in seen["headers"]["Authorization"]
    assert "/us-east-1/es/aws4_request" in seen["headers"]["Authorization"]


def test_the_role_fits(batch, index, to_spare):
    """The request to OpenSearch is no call of boto3, so mockkit cannot see that `es:ESHttpPost` is needed."""
    index(errors={"mug": WRONG})
    batch(product("mug"))
    assert to_spare(stream=True) == ["es:ESHttpPost"]
