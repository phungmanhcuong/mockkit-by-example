"""The structure itself is tested, or it is gone in a year."""

import ast
from pathlib import Path

import pytest
from mockkit.scan import places, read

SRC = Path(__file__).parents[1] / "src/giftcards"


def imports(file):
    tree = ast.parse((SRC / file).read_text(encoding="utf-8"))
    froms = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    return froms | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}


@pytest.mark.parametrize(
    "module, only", [("boto3", {"cards.py"}), ("urllib3", {"shop.py"}), ("os", {"settings.py"})]
)
def test_the_outside_has_one_door_each(module, only):
    assert {f.name for f in SRC.glob("*.py") if module in imports(f.name)} == only


def test_the_rules_know_nobody():
    assert imports("rules.py") == {"dataclasses", "datetime"}


def test_mockkit_scan_agrees():
    """One place to start, the rules without a mock, and nothing left to cut."""
    start, rules, mixed = places(read([SRC]))
    assert [p.f.name for p in start] == ["giftcards.handler.handler"]
    assert "giftcards.rules.redeem" in [p.f.name for p in rules]
    assert mixed == []
