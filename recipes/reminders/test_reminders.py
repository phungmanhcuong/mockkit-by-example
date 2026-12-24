"""Letters about late invoices: the right one, once, to everybody, also when the night is cut short.

The mock files are written in Jsonnet: `mocks/shop.jsonnet` is one file for all the small cases, and
`mocks/many.jsonnet` makes 120 invoices in pages from a few lines.
"""

from datetime import UTC, datetime

import boto3
import pytest
from botocore.exceptions import ReadTimeoutError

NONE = {"sent": 0, "had it": 0, "by post": 0, "failed": 0, "finished": True}
NO = {"error": {"code": "MessageRejected", "message": "Email address is not verified."}, "times": 1}
SHOP = {"Version": "2012-10-17", "Statement": {"Effect": "Allow", "Action": "dynamodb:*", "Resource": "*"}}


def shop(**values):
    """One late invoice, and what is different about it."""
    return pytest.mark.mockkit("mocks/shop.jsonnet", values=values)


@pytest.fixture(autouse=True)
def frozen(mockkit):
    mockkit.clock.set(datetime(2026, 12, 31, 2, 0, tzinfo=UTC))
    with mockkit.clock.frozen():
        yield


@pytest.fixture
def letters(mockkit):
    """What was sent: address, subject and text of each letter."""

    def sent():
        mails = [c.request for c in mockkit.calls if c.target == "sesv2.SendEmail"]
        simple = [(m["Destination"]["ToAddresses"][0], m["Content"]["Simple"]) for m in mails]
        return [(to, s["Subject"]["Data"], s["Body"]["Text"]["Data"]) for to, s in simple]

    return sent


@pytest.fixture
def noted(mockkit):
    """The letter that is written down for each invoice."""
    return lambda: {i["pk"]: i.get("letter") for i in mockkit.items("invoices")}


@pytest.mark.parametrize(
    "days, language, subject",
    [
        pytest.param(days, language, subject, marks=shop(days=days, language=language))
        for language, subjects in {
            "en": ("A friendly reminder", "Second reminder", "Last reminder"),
            "de": ("Freundliche Erinnerung", "Zweite Mahnung", "Letzte Mahnung"),
        }.items()
        for days, subject in zip((3, 14, 30), subjects, strict=True)
    ],
)
def test_the_right_letter_in_the_right_language(run, letters, days, language, subject):
    assert run({}) == {**NONE, "sent": 1}
    assert letters() == [("ann@mail.example", subject, "i-1: 42.00")]


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(NONE, marks=shop(days=2), id="not late enough"),
        pytest.param(NONE, marks=shop(days=40, status="PAID"), id="paid"),
        pytest.param({**NONE, "had it": 1}, marks=shop(days=13, letter=1), id="had this letter"),
        pytest.param({**NONE, "had it": 1}, marks=shop(days=60, letter=3), id="had the last one"),
        pytest.param({**NONE, "by post": 1}, marks=shop(days=14, mail=False), id="wants no e-mail"),
    ],
)
def test_no_letter(run, letters, noted, result):
    before = noted()
    assert run({}) == result
    assert letters() == []
    assert noted() == before


@shop(days=14, letter=1)
def test_the_second_letter_follows_the_first(run, letters, noted):
    run({})
    assert [subject for _, subject, _ in letters()] == ["Second reminder"]
    assert noted() == {"i-1": 2}


@shop()
def test_the_night_runs_twice(run, letters):
    run({})
    assert run({}) == {**NONE, "had it": 1}
    assert len(letters()) == 1


@shop()
def test_two_nights_at_the_same_moment(run, letters, mockkit):
    """Both read the invoice before one of them writes. The table lets only one through."""
    mockkit.meet("dynamodb.Query", 2)
    results = mockkit.together(2, lambda _: run({}))
    assert sorted(r["sent"] for r in results) == [0, 1]
    assert len(letters()) == 1


@shop()
def test_it_is_paid_while_the_night_runs(run, letters, mockkit):
    """The list was read before the money came."""

    def pay(request):
        key = {"pk": "i-1", "due": "2026-12-28", "customer": "ann", "status": "PAID", "cents": 4200}
        with mockkit.as_role(SHOP, "shop"):
            boto3.resource("dynamodb").Table("invoices").put_item(Item=key)
        return {"Item": {"pk": "ann", "language": "en", "mail": "ann@mail.example"}}

    mockkit.answer("dynamodb.GetItem", pay, plain=True)
    assert run({}) == {**NONE, "had it": 1}
    assert letters() == []


@shop(days=14, letter=1, ses=NO)
def test_ses_says_no(run, noted, mockkit):
    """Nothing was sent, so the note goes back to what it was, and tomorrow is another try."""
    assert run({}) == {**NONE, "failed": 1}
    assert noted() == {"i-1": 1}
    mockkit.answer("sesv2.SendEmail", lambda request: {"MessageId": "m-2"})
    mockkit.clock.advance(days=1)  # by then the index shows the note as it is now
    assert run({}) == {**NONE, "sent": 1}
    assert noted() == {"i-1": 2}


@shop(ses=None)
def test_no_answer_from_ses(run, noted, mockkit):
    """Perhaps the letter is on its way. The note stays: better none than two."""

    def silence(request):
        raise ReadTimeoutError(endpoint_url="ses")

    mockkit.answer("sesv2.SendEmail", silence)
    with pytest.raises(ReadTimeoutError):
        run({})
    assert noted() == {"i-1": 1}


@pytest.mark.mockkit("mocks/many.jsonnet")
def test_all_pages(run, letters, noted, mockkit):
    assert run({}) == {**NONE, "sent": 120}
    assert mockkit.verify("dynamodb.Query", times=3)
    assert len(set(letters())) == 120
    assert letters()[-1] == ("c-60@mail.example", "A friendly reminder", "i-120: 120.00")
    assert set(noted().values()) == {1}


@pytest.mark.mockkit("mocks/many.jsonnet", values={"count": 4, "size": 2, "ses": None})
def test_the_time_runs_out(run, letters, mockkit):
    """It stops between two letters, never inside one. The next run does the rest."""

    def slow(request):
        mockkit.clock.advance(seconds=13)
        return {"MessageId": "m"}

    mockkit.answer("sesv2.SendEmail", slow)
    assert run({}, timeout=30) == {**NONE, "sent": 2, "finished": False}
    assert len(letters()) == 2


@shop()
def test_the_role_fits(run, to_spare):
    run({})
    assert to_spare() == []
