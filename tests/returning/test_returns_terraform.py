"""Names the code, the tests and terraform/returns.tf must share."""

import json
import re
from pathlib import Path

import pytest
from machine import FILE

ROOT = Path(__file__).resolve().parents[2]
TERRAFORM = (ROOT / "terraform/returns.tf").read_text(encoding="utf-8")
SOURCES = {p.stem: p.read_text(encoding="utf-8") for p in (ROOT / "src/returns").glob("*.py")}
MOCKS = [json.loads(p.read_text(encoding="utf-8")) for p in (Path(__file__).parent / "mocks").glob("*.json")]
BLOCK = TERRAFORM[TERRAFORM.index("  returns = {") : TERRAFORM.index("  # written out")]
FUNCTIONS = dict(re.findall(r"\n    (\w+) = \{(.*?)\n    \}", BLOCK, re.DOTALL))


def reads(module, seen=None):
    """The variables a module reads, with those of the modules it imports."""
    seen = seen if seen is not None else set()
    if module in seen or module not in SOURCES:
        return set()
    seen.add(module)
    text = SOURCES[module]
    imported = re.findall(r"^from \. import (.+)$", text, re.MULTILINE)
    names = {n.strip() for line in imported for n in line.split(",")}
    return set(re.findall(r'os\.environ\["(\w+)"\]', text)).union(*(reads(n, seen) for n in names))


@pytest.mark.parametrize("function", FUNCTIONS)
def test_each_function_gets_the_variables_it_reads(function):
    """Too many is fine only where a shared module could use one that this function never needs."""
    given = set(re.findall(r"\b([A-Z][A-Z_]+)\s*= ", FUNCTIONS[function]))
    assert given <= reads(function)
    own = set(re.findall(r'os\.environ\["(\w+)"\]', SOURCES[function]))
    assert own <= given


def test_every_function_exists():
    assert len(FUNCTIONS) == 11
    for name in FUNCTIONS:
        assert "def handler(" in SOURCES[name]


def test_the_routes_are_those_of_the_code():
    routes = r'"(POST /[^"]*)"'
    code = set(re.findall(rf"case {routes}", SOURCES["claims"])) | {"POST /payments/events"}
    assert set(re.findall(routes, TERRAFORM)) == code


def test_the_workflow_uses_functions_that_exist_and_states_that_are_reached():
    text = FILE.read_text(encoding="utf-8")
    assert set(re.findall(r"\$\{(\w+)\}", text)) <= set(FUNCTIONS)
    definition = json.loads(text)
    targets = set(re.findall(r'"(?:Next|Default|StartAt)": "([^"]+)"', text))
    assert targets == set(definition["States"])


def test_the_tests_filter_the_news_as_terraform_does():
    listeners = json.loads((ROOT / "terraform/events/return-news.json").read_text(encoding="utf-8"))
    used = {
        s["to"].removeprefix("lambda:"): s["filter_policy"]["kind"]
        for mock in MOCKS
        for s in mock.get("resources", {}).get("subscriptions", [])
        if s["topic"] == "news"
    }
    assert used == listeners
