"""Moves money between two accounts in a MySQL database (Aurora, RDS).

One connection is kept between calls, as Lambda functions do. So the function must cope with a connection
that died while nobody called, a password that was changed, a deadlock, and a failover that turns the writer
into a reader. The hard one is a connection that breaks during COMMIT: then nobody knows whether the money
moved.
"""

import json
import os
import random
import time
from contextlib import suppress
from functools import cache
from typing import Any

import boto3
import pymysql

DEADLOCK, LOCK_TIMEOUT, DUPLICATE, ACCESS_DENIED, TOO_MANY, READ_ONLY = 1213, 1205, 1062, 1045, 1040, 1290
TRIES = 4


class NotEnough(Exception):
    pass


class NoAccount(Exception):
    pass


@cache
def login() -> dict[str, Any]:
    secret = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["DB_SECRET"])
    return dict(json.loads(secret["SecretString"]))


@cache
def connection() -> Any:
    who = login()
    return pymysql.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ["DB_PORT"]),
        user=who["username"],
        password=who["password"],
        database="bank",
        connect_timeout=5,
        read_timeout=10,
        autocommit=False,
    )


def forget() -> None:
    """The next try gets a new connection."""
    if connection.cache_info().currsize:
        with suppress(pymysql.Error):  # it may be dead already
            connection().close()
        connection.cache_clear()


def move(db: Any, key: str, source: str, target: str, cents: int) -> None:
    """Everything up to the commit. The key of a transfer is unique: a second one is a duplicate."""
    with db.cursor() as cursor:
        # always in the same order: two transfers in opposite directions would wait for each other otherwise
        cursor.execute(
            "SELECT id, cents FROM accounts WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
            sorted((source, target)),
        )
        found = dict(cursor.fetchall())
        if len(found) != 2:
            raise NoAccount
        cursor.execute(
            "INSERT INTO transfers (id, source, target, cents) VALUES (%s, %s, %s, %s)",
            (key, source, target, cents),
        )
        if found[source] < cents:
            raise NotEnough
        cursor.execute("UPDATE accounts SET cents = cents - %s WHERE id = %s", (cents, source))
        cursor.execute("UPDATE accounts SET cents = cents + %s WHERE id = %s", (cents, target))


def done_before(key: str) -> tuple[Any, ...] | None:
    db = connection()
    with db.cursor() as cursor:
        cursor.execute("SELECT source, target, cents FROM transfers WHERE id = %s", (key,))
        row = cursor.fetchone()
    db.rollback()  # ends the read, so that the next one does not see old data
    return tuple(row) if row else None


def transfer(key: str, source: str, target: str, cents: int) -> str:
    """ "moved", or "moved before" when this key is on record with the same data."""
    for attempt in range(1, TRIES + 1):
        in_doubt = False
        try:
            db = connection()
            move(db, key, source, target, cents)
            in_doubt = True
            db.commit()
            return "moved"
        except (NotEnough, NoAccount):
            db.rollback()
            raise
        except pymysql.Error as e:
            code = e.args[0] if e.args else 0
            if code == DUPLICATE:
                db.rollback()
                if done_before(key) != (source, target, cents):
                    raise ValueError("this key was used for another transfer") from None
                return "moved before"
            if code in (DEADLOCK, LOCK_TIMEOUT):
                db.rollback()  # after a lock timeout MySQL keeps the transaction open
            else:
                forget()  # the connection is dead (2006, 2013), or it leads to a reader now (1290)
            if code == ACCESS_DENIED:
                login.cache_clear()  # the password was changed: ask for the new one
            if attempt == TRIES or not (in_doubt or worth_another_try(code)):
                raise
            time.sleep(random.uniform(0, 0.05 * 2**attempt))  # noqa: S311
            # in doubt nothing special is needed: when the money did move, the next try finds the key
    raise AssertionError("not reached")


def worth_another_try(code: int) -> bool:
    return code in (DEADLOCK, LOCK_TIMEOUT, ACCESS_DENIED, TOO_MANY, READ_ONLY) or 2000 <= code < 2100


def reply(status: int, **body: Any) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    body, key = json.loads(event.get("body") or "{}"), event["headers"].get("idempotency-key", "")
    source, target, cents = body.get("from"), body.get("to"), body.get("cents")
    if not (key and isinstance(source, str) and isinstance(target, str) and source != target):
        return reply(400, error="two different accounts and an Idempotency-Key, please")
    if type(cents) is not int or cents <= 0:
        return reply(400, error="cents: a whole number above 0")
    try:
        return reply(200, result=transfer(key, source, target, cents))
    except NotEnough:
        return reply(409, error="not enough money")
    except NoAccount:
        return reply(404, error="no such account")
    except ValueError as e:
        return reply(422, error=str(e))
    except pymysql.Error as e:
        print(json.dumps({"error": str(e)}))
        return reply(503, error="please try again with the same key")
