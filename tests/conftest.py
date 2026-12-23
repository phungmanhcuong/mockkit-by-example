import pytest

from orders import carrier


@pytest.fixture(autouse=True)
def a_new_lambda_environment():
    """The worker keeps the carrier's token between calls; every test starts without it."""
    carrier._token.cache_clear()
