"""A FIFO queue: what stays in order, what may overtake, and what one bad message does to its neighbours."""

import json

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/stock.json", weather="calm")


@pytest.fixture
def send():
    """`send(("kettle", 1, +5), ...)`: article, number and change of each movement."""

    def moves(*moves, again=""):
        sqs = boto3.client("sqs")
        queue = sqs.get_queue_url(QueueName="moves.fifo")["QueueUrl"]
        for sku, number, change in moves:
            sqs.send_message(
                QueueUrl=queue,
                MessageBody=json.dumps({"number": number, "change": change}),
                MessageGroupId=sku,
                MessageDeduplicationId=f"{sku}-{number}{again}",
            )

    return moves


@pytest.fixture
def follow(story, app, role):
    def on():
        how = {"batch_size": 10, "report_batch_item_failures": True, "max_receive_count": 10, "timeout": 30}
        story.on("moves.fifo", "it is booked", app.handler, function_name="moves", policy=role(), **how)

    return on


@pytest.fixture
def stock(mockkit):
    return lambda: {i["pk"]: i["qty"] for i in mockkit.items("stock")}


def record(sku, number, change, tries=1):
    body = json.dumps({"number": number, "change": change})
    more = {"MessageGroupId": sku, "ApproximateReceiveCount": str(tries)}
    return {"messageId": f"{sku}-{number}", "body": body, "attributes": more}


@pytest.fixture
def batch(run):
    """The function alone, with one batch. Returns the messages that have to come again."""

    def one(*moves):
        answer = run({"Records": [record(*m) if isinstance(m, tuple) else m for m in moves]})
        return [f["itemIdentifier"] for f in answer["batchItemFailures"]]

    return one


def test_the_order_counts(story, send, follow, stock):
    """Out before in would be refused: the kettles are not there yet."""
    follow()
    story.when(
        "kettles come and go", send, ("kettle", 1, 5), ("kettle", 2, -4), ("kettle", 3, 2), ("kettle", 4, -3)
    )
    assert stock() == {"kettle": 0, "mug": 10}


def test_all_later_ones_of_the_article_go_back(batch, stock):
    """Number 3 could be booked. But then number 2 would come after it, and be taken for an old one."""
    left = batch(("kettle", 1, 5), ("kettle", 2, -9), ("kettle", 3, 1), ("mug", 1, -1), ("mug", 2, -1))
    assert left == ["kettle-2", "kettle-3"]
    assert stock() == {"kettle": 5, "mug": 8}


def test_a_movement_that_never_works(story, send, follow, stock, mockkit):
    """After three tries it is set aside, and only that one. The movement behind it came back just as often: a
    dead-letter queue after three tries would take both."""
    follow()
    story.when("one is wrong", send, ("kettle", 1, 5), ("kettle", 2, -9), ("kettle", 3, 1), ("mug", 1, -1))
    assert stock() == {"kettle": 6, "mug": 9}
    (note,) = mockkit.messages("refused.fifo")
    assert note == {"movement": '{"number": 2, "change": -9}', "why": "kettle: only 5 left, 9 wanted"}


def test_the_same_movement_twice(story, send, follow, stock, mockkit):
    """Within five minutes the queue drops the second one. After that the table has to notice it."""
    follow()
    story.when("a mug is sold", send, ("mug", 1, -1))
    story.when("the shop sends it again", send, ("mug", 1, -1))
    mockkit.clock.advance(minutes=6)
    story.when("and again, later", send, ("mug", 1, -1))
    assert stock()["mug"] == 9


def test_an_old_movement_comes_after_a_newer_one(batch, stock):
    batch(("mug", 1, -1), ("mug", 2, -2))
    assert batch(("mug", 1, -1)) == []
    assert stock()["mug"] == 7


def test_a_batch_that_was_half_done_comes_again(batch, stock):
    batch(("mug", 1, -1), ("mug", 2, -20))
    batch(("mug", 1, -1), ("mug", 2, -2), ("mug", 3, -1))
    assert stock()["mug"] == 6


def test_articles_are_booked_at_the_same_time(batch, stock, mockkit):
    """`meet` lets both updates wait for each other. One after the other, they would never meet."""
    mockkit.meet("dynamodb.UpdateItem", 2)
    assert batch(("kettle", 1, 5), ("mug", 1, 5)) == []
    assert stock() == {"kettle": 5, "mug": 15}


@pytest.mark.parametrize("body", ["", "[]", "{}", '{"number": 1}', '{"number": "x", "change": 1}'])
def test_a_message_that_is_none(batch, stock, body):
    assert batch({**record("mug", 1, 1), "body": body}, ("mug", 2, 1), ("kettle", 1, 1)) == ["mug-1", "mug-2"]
    assert stock() == {"kettle": 1, "mug": 10}


def test_a_new_article(batch, stock):
    batch(("cup", 1, 7))
    assert stock()["cup"] == 7


def test_nothing_goes_out_of_a_new_article(batch, stock):
    assert batch(("cup", 1, -7)) == ["cup-1"]
    assert "cup" not in stock()


def test_dynamodb_is_down(batch, mockkit):
    """All of the batch comes again. Nothing is lost, and nothing is booked twice."""
    error = {"code": "InternalServerError", "message": "no"}
    mockkit.load_doc({"aws": [{"service": "dynamodb", "operation": "UpdateItem", "error": error}]})
    assert batch(("kettle", 1, 5, 9), ("mug", 1, 5, 9)) == ["kettle-1", "mug-1"]  # also at the ninth try
    assert mockkit.messages("refused.fifo") == []


def test_it_cannot_be_set_aside(role, run):
    """Then it stays in its queue."""
    answer = run({"Records": [record("mug", 1, -99, tries=3)]}, policy=role(without="sqs:SendMessage"))
    assert answer == {"batchItemFailures": [{"itemIdentifier": "mug-1"}]}


def test_the_role_fits(batch, to_spare):
    batch(("kettle", 1, 5), ("mug", 1, -99, 3))
    assert to_spare() == []
