"""Names that the code and Terraform must agree on. No test of the code alone would see a difference."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERRAFORM = (ROOT / "terraform/main.tf").read_text(encoding="utf-8")
CODE = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src/orders").glob("*.py"))


def test_every_variable_the_code_reads_is_set_and_no_other():
    read = set(re.findall(r'os\.environ\["(\w+)"\]', CODE))
    assert read == set(re.findall(r"\b([A-Z][A-Z_]+)\s*= (?:var|aws_)", TERRAFORM))


def test_every_route_of_the_api_exists_in_the_code_and_back():
    routes = r'"((?:GET|POST|PUT|PATCH|DELETE) /[^"]*)"'
    assert set(re.findall(rf"case {routes}", CODE)) == set(re.findall(routes, TERRAFORM))


def test_the_handlers_exist():
    for module, name in re.findall(r'handler\s*= "orders\.(\w+)\.(\w+)"', TERRAFORM):
        assert f"def {name}(" in (ROOT / f"src/orders/{module}.py").read_text(encoding="utf-8")
