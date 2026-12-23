"""Names the code and terraform/quotes.tf must share."""

import re
from pathlib import Path

import pytest

from quotes import call, reprice

ROOT = Path(__file__).resolve().parents[2]
TERRAFORM = (ROOT / "terraform/quotes.tf").read_text(encoding="utf-8")
SOURCES = {p.stem: p.read_text(encoding="utf-8") for p in (ROOT / "src/quotes").glob("*.py")}
SHARED = set(re.findall(r"\b([A-Z_]+_FUNCTION)\s*=", TERRAFORM))
BLOCK = TERRAFORM[TERRAFORM.index("  quotes = {") : TERRAFORM.index('resource "aws_dynamodb_table"')]
FUNCTIONS = dict(re.findall(r"\n    (\w+) = \{(.*?)\n    \}", BLOCK, re.DOTALL))
TIMEOUTS = {name: int(re.search(r"timeout\s*= (\d+)", block)[1]) for name, block in FUNCTIONS.items()}


@pytest.mark.parametrize("name", FUNCTIONS)
def test_each_function_gets_the_variables_it_reads(name):
    read = {name} | ({"pricing"} if "pricing" in SOURCES[name] else set())
    wanted = {v for m in read for v in re.findall(r'os\.environ\["(\w+)"\]', SOURCES[m])}
    block = FUNCTIONS[name]
    given = set(re.findall(r"\b([A-Z_]{4,})\s*=", block)) | (SHARED if "local.pricing" in block else set())
    assert given == wanted


def test_a_role_names_each_function_as_the_code_calls_it():
    """With its alias: a role for `tax:live` does not allow a call to `tax`."""
    called = dict(re.findall(r'(\w+)_FUNCTION\s*= "\$\{var\.name\}-quotes-([\w:]+)"', TERRAFORM))
    allowed = set(re.findall(r'"\$\{local\.quotes_arn\}-([\w:]+)"', TERRAFORM))
    assert set(called.values()) == {"discount", "tax:live", "audit"} == allowed - {"reprice"}


def test_the_handlers_exist():
    assert set(FUNCTIONS) == {name for name, text in SOURCES.items() if "def handler(" in text}


def test_who_waits_waits_longer_than_the_other_runs():
    """Else the client gives up, tries again, and the function runs twice."""
    assert call.CONFIG.read_timeout > max(TIMEOUTS["tax"], TIMEOUTS["discount"])


def test_the_spare_time_is_enough_for_one_quote():
    one_call = call.CONFIG.read_timeout * call.CONFIG.retries["total_max_attempts"]
    assert 2 * one_call * 1000 <= reprice.SPARE_MS < TIMEOUTS["reprice"] * 1000 / 2
