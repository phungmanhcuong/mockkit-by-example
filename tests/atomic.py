"""One conditional write at a time, as AWS does it.

moto looks whether a condition holds and writes in two steps. Two threads can both pass the first step, which
cannot happen on AWS. Everything around the writes still runs at the same moment.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from unittest import mock

from botocore.client import BaseClient

WRITES = {"PutObject", "PutItem", "UpdateItem", "TransactWriteItems"}


@contextmanager
def one_write_at_a_time() -> Iterator[None]:
    """Only around the threads: mockkit tells the test's own calls from the code's by the calling file."""
    lock, call = threading.Lock(), BaseClient._make_api_call

    def locked(self, operation, request):
        if operation not in WRITES:
            return call(self, operation, request)
        with lock:
            return call(self, operation, request)

    with mock.patch.object(BaseClient, "_make_api_call", locked):
        yield
