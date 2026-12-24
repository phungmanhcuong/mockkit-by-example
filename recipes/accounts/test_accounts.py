"""A SQL transaction and what can break it. mockkit plays a MySQL server; the driver is the real one."""

import json

import pytest
from mockkit import sources

pytestmark = pytest.mark.mockkit("mocks/bank.json", weather="calm")

TAKE = "UPDATE accounts SET cents = cents - 700 WHERE id = 'ann'"
GIVE = "UPDATE accounts SET cents = cents + 700 WHERE id = 'bob'"
RECORD = "INSERT INTO transfers (id, source, target, cents) VALUES ('k-1', 'ann', 'bob', 700)"
MOVED = [RECORD, TAKE, GIVE]


@pytest.fixture(autouse=True)
def waits(app, monkeypatch):
    """How long the function would have slept between its tries."""
    seconds = []
    monkeypatch.setattr(app.time, "sleep", seconds.append)
    return seconds


@pytest.fixture
def send(run, mockkit):
    usual = iter(["mocks/usual.json"])

    def request(source="ann", target="bob", cents=700, key="k-1", **more):
        body = {"from": source, "to": target, "cents": cents}
        event = sources.http_api(
            "POST", "/transfers", json=body, headers={"idempotency-key": key}, route="POST /transfers"
        )
        for file in usual:  # after the answers of the test: the first that fits counts
            mockkit.load(file)
        return run(event, **more)

    return request


@pytest.fixture
def sql(mockkit):
    """`sql(statement, error=...)`: this answer comes once, before the usual one."""

    def stub(statement, **answer):
        mockkit.load_doc({"mysql": [{"sql": statement, "times": 1, **answer}]})

    return stub


@pytest.fixture
def committed(mockkit):
    return lambda: [getattr(s, "sql", s) for s in mockkit.mysql.committed]


ON_RECORD = "SELECT source, target, cents FROM transfers WHERE id = 'k-1'"


def test_money_moves(send, committed):
    assert send().json() == {"result": "moved"}
    assert committed() == MOVED


def test_not_enough_money(send, committed, mockkit):
    """The record of the transfer was written already. It must go with the rest."""
    assert send(source="bob", target="ann").status == 409
    assert committed() == []
    assert len(mockkit.mysql.rolled_back) == 1


def test_an_account_that_is_not_there(send, sql, committed):
    statement = "SELECT id, cents FROM accounts WHERE id IN ('ann', 'eve') ORDER BY id FOR UPDATE"
    sql(statement, columns=["id", "cents"], rows=[["ann", 10_000]])
    assert send(target="eve").status == 404
    assert committed() == []


def test_the_accounts_are_always_locked_in_the_same_order(send):
    """There and back use the same statement. Otherwise there is a deadlock, now and then."""
    assert [send().status, send(source="bob", target="ann", cents=1, key="k-2").status] == [200, 200]


@pytest.mark.parametrize("code", [1213, 1205])
def test_another_transaction_was_in_the_way(send, sql, committed, waits, code):
    sql(TAKE, error={"code": code, "message": "try restarting transaction"})
    assert send().json() == {"result": "moved"}
    assert committed() == MOVED  # once, though it ran twice
    assert len(waits) == 1


def test_it_does_not_try_for_ever(send, mockkit, app, waits, committed):
    error = {"code": 1213, "message": "Deadlock found when trying to get lock"}
    mockkit.load_doc({"mysql": [{"sql": TAKE, "error": error, "times": app.TRIES}]})
    assert send().status == 503
    assert (committed(), len(waits)) == ([], app.TRIES - 1)


def test_the_same_transfer_twice(send, sql, committed):
    sql(RECORD, affected_rows=1)
    sql(RECORD, error={"code": 1062, "message": "Duplicate entry 'k-1' for key 'PRIMARY'"})
    sql(ON_RECORD, columns=["source", "target", "cents"], rows=[["ann", "bob", 700]])
    assert [send().json()["result"], send().json()["result"]] == ["moved", "moved before"]
    assert committed() == MOVED


def test_the_same_key_for_another_transfer(send, sql):
    sql(RECORD, error={"code": 1062, "message": "Duplicate entry 'k-1' for key 'PRIMARY'"})
    sql(ON_RECORD, columns=["source", "target", "cents"], rows=[["ann", "bob", 9]])
    assert send().status == 422


def test_the_connection_is_used_again(send, mockkit, app):
    first = send() and app.connection()
    assert send(key="k-2").status == 200
    assert app.connection() is first
    mockkit.verify("secretsmanager.GetSecretValue", times=1)


def test_the_connection_died_while_nobody_called(send, mockkit, committed):
    send()
    mockkit.mysql.drop_connections()
    assert send(key="k-2").json() == {"result": "moved"}
    assert len(committed()) == 6


def test_the_password_was_changed(send, mockkit):
    """The function still knows the old one. It asks for the secret again, once."""
    old = {"SecretString": json.dumps({"username": "bank", "password": "old"})}
    stub = {"service": "secretsmanager", "operation": "GetSecretValue", "response": old, "times": 1}
    mockkit.load_doc({"aws": [stub]})
    assert send().status == 200
    mockkit.verify("secretsmanager.GetSecretValue", times=2)


@pytest.mark.parametrize(("times", "status"), [(3, 200), (4, 503)])
def test_the_database_has_no_free_connection(send, mockkit, times, status):
    error = {"code": 1040, "message": "Too many connections"}
    mockkit.load_doc({"mysql": [{"connect": True, "error": error, "times": times}]})
    assert send().status == status


def test_the_answer_to_the_commit_is_lost_and_the_money_moved(send, sql, committed):
    """The next try finds the record of the first one. Without a unique key, Ann would pay twice."""
    sql("COMMIT", fault="connection_reset")
    sql(RECORD, affected_rows=1)
    sql(RECORD, error={"code": 1062, "message": "Duplicate entry 'k-1' for key 'PRIMARY'"})
    sql(ON_RECORD, columns=["source", "target", "cents"], rows=[["ann", "bob", 700]])
    assert send().json() == {"result": "moved before"}
    assert committed() == MOVED


def test_a_failover(send, mockkit, app):
    """The old writer only reads now. The function must let the connection go, not repeat the statement."""
    send()
    old = app.connection()
    mockkit.mysql.failover()
    assert send(key="k-2").status == 503  # in this test the address still leads to the old writer
    assert app.connection.cache_info().currsize == 0
    mockkit.mysql.failover()
    assert send(key="k-3").status == 200
    assert app.connection() is not old


@pytest.mark.parametrize(
    "change", [{"cents": 0}, {"cents": -5}, {"cents": 1.5}, {"cents": True}, {"target": "ann"}, {"key": ""}]
)
def test_a_wrong_request_does_not_reach_the_database(send, mockkit, change):
    assert send(**change).status == 400
    assert mockkit.calls == []


def test_the_role_fits(send, to_spare):
    send()
    assert to_spare() == []
