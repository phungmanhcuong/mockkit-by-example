"""A job that runs somewhere else. The waiting takes no time here: `sleep` moves the clock of the test."""

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/reports.json", weather="calm")


@pytest.fixture(autouse=True)
def pauses(app, mockkit, monkeypatch):
    seconds = []

    def sleep(count):
        seconds.append(count)
        mockkit.clock.advance(seconds=count)

    monkeypatch.setattr(app.time, "sleep", sleep)
    return seconds


@pytest.fixture
def athena(mockkit):
    """`athena("QUEUED", "RUNNING", "SUCCEEDED")`: a query and its states; the last one repeats."""
    stub = {"service": "athena"}

    def query(*states, name="q-1", reason=None, retryable=False):
        start = {"operation": "StartQueryExecution", "response": {"QueryExecutionId": name}, "times": 1}
        doc = [{**stub, **start}]
        for n, state in enumerate(states):
            status = {"State": state}
            if state == "FAILED":
                error = {"ErrorCategory": 1, "ErrorType": 1, "Retryable": retryable}
                status |= {"StateChangeReason": reason, "AthenaError": error}
            found = {
                "QueryExecutionId": name,
                "Status": status,
                "Statistics": {"DataScannedInBytes": 12_345_678},
            }
            answer = {"response": {"QueryExecution": found}, "match": {"QueryExecutionId": name}}
            once = {} if n == len(states) - 1 else {"times": 1}
            doc.append({**stub, "operation": "GetQueryExecution", **answer, **once})
        mockkit.load_doc({"aws": doc})

    return query


@pytest.fixture
def pages(mockkit):
    """`pages(rows, rows)`: the result in pages. Page 2 is only for who sends the token of page 1."""

    def results(*parts, name="q-1"):
        doc = []
        for n, part in enumerate(parts):
            lines = [{"Data": [{} if c is None else {"VarCharValue": c} for c in row]} for row in part]
            more = {"NextToken": f"t-{n}"} if n < len(parts) - 1 else {}
            response = {"ResultSet": {"Rows": lines}, **more}
            doc.append(
                {
                    "service": "athena",
                    "operation": "GetQueryResults",
                    "strict_pages": True,
                    "match": {"QueryExecutionId": name},
                    "response": response,
                }
            )
        mockkit.load_doc({"aws": doc})

    return results


HEADER = ["country", "orders", "cents"]


def report(month="2026-11"):
    return boto3.client("s3").get_object(Bucket="reports", Key=f"sales/{month}.csv")["Body"].read().decode()


def test_a_report(run, athena, pages, pauses):
    athena("QUEUED", "RUNNING", "RUNNING", "SUCCEEDED")
    pages([HEADER, ["DE", "12", "50400"], ["SG", "3", "9900"]])
    news = {"report": "s3://reports/sales/2026-11.csv", "countries": 2, "megabytes": 12.3}
    assert run({"month": "2026-11"}) == news
    assert report() == "country,orders,cents\nDE,12,50400\nSG,3,9900\n"
    assert pauses == [0.5, 0.75, 1.125]  # it asks less and less often


def test_a_result_in_pages(run, athena, pages):
    """Only the first page has the header. A cell without a value comes without a key."""
    athena("SUCCEEDED")
    pages([HEADER, [None, "1", "100"]], [["DE", "12", "50400"]], [["SG", "3", "9900"]])
    assert run({"month": "2026-11"})["countries"] == 3
    assert report().splitlines()[1:] == [",1,100", "DE,12,50400", "SG,3,9900"]


def test_a_month_without_orders(run, athena, pages):
    athena("SUCCEEDED")
    pages([HEADER])
    assert run({"month": "2026-11"})["countries"] == 0


def test_the_query_takes_too_long(run, athena, mockkit):
    """It is stopped: it would cost money and nobody would read the result."""
    athena("RUNNING")
    mockkit.answer("athena.StopQueryExecution", lambda request: {}, times=1)
    with pytest.raises(TimeoutError, match="q-1"):
        run({"month": "2026-11"}, timeout=60)
    assert mockkit.clock.now().second < 50
    assert mockkit.objects("reports") == {}


def test_a_query_with_a_mistake(run, athena):
    athena("RUNNING", "FAILED", reason="COLUMN_NOT_FOUND: line 2:8")
    with pytest.raises(Exception, match="COLUMN_NOT_FOUND"):
        run({"month": "2026-11"})


def test_athena_had_a_bad_moment(run, athena, pages, mockkit):
    """Athena says itself that another try may help. It needs a new token, or it is the failed query again."""
    athena("FAILED", reason="GENERIC_INTERNAL_ERROR", retryable=True)
    athena("SUCCEEDED", name="q-2")
    pages([HEADER], name="q-2")
    run({"month": "2026-11"})
    first, second = mockkit.verify("athena.StartQueryExecution", times=2)
    assert first.request["ClientRequestToken"] != second.request["ClientRequestToken"]


def test_the_same_event_twice(run, mockkit, pages, athena):
    """Lambda may repeat an event. For the same token Athena gives the query it has and reads nothing."""
    athena("SUCCEEDED")
    pages([HEADER])
    run({"month": "2026-11"})
    start = {"service": "athena", "operation": "StartQueryExecution", "response": {"QueryExecutionId": "q-1"}}
    mockkit.load_doc({"aws": [start]})
    run({"month": "2026-11"})
    first, second = mockkit.verify("athena.StartQueryExecution", times=2)
    assert first.request == second.request


@pytest.mark.parametrize("month", ["", "2026", "2026-13", "2026-11' OR '1'='1", "2026-11\n", None])
def test_not_a_month(run, mockkit, month):
    with pytest.raises(ValueError, match="not a month"):
        run({"month": month})
    assert mockkit.calls == []


def test_the_month_is_a_parameter_and_not_part_of_the_query(run, athena, pages, mockkit):
    athena("SUCCEEDED")
    pages([HEADER])
    run({"month": "2026-11"})
    (start,) = mockkit.verify("athena.StartQueryExecution")
    assert "2026" not in start.request["QueryString"]
    assert start.request["ExecutionParameters"] == ["'2026-11'"]


def test_the_role_is_enough_also_for_stopping(run, athena, pages, mockkit, to_spare):
    athena("SUCCEEDED")
    pages([HEADER])
    run({"month": "2026-11"})
    assert to_spare() == ["athena:StopQueryExecution"]  # needed on a bad day only, and quickly forgotten
