"""What the tests of old code share: the date stands still and nobody waits."""

from datetime import UTC, datetime

import pytest


@pytest.fixture(autouse=True)
def frozen(mockkit):
    """24 December 2026, for `datetime.now()` in the old code, too."""
    mockkit.clock.set(datetime(2026, 12, 24, 1, 0, tzinfo=UTC))
    with mockkit.clock.frozen():
        yield


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """How long the code would have slept."""
    seconds = []
    monkeypatch.setattr("time.sleep", seconds.append)
    return seconds
