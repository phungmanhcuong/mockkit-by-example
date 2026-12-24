"""The borders between the files. They hold only as long as a test looks at them."""

import ast
import re

import pytest

from checkout.conftest import FILES, HERE

TEXT = {
    p.stem: p.read_text(encoding="utf-8")
    for p in HERE.glob("*.py")
    if not re.match(r"test_|conftest|__init__", p.stem)
}
HANDLERS = {"app", "cancel", "sweep"}
PURE = {"errors", "money", "pricing", "basket"}
SHARED = {"errors", "money"}  # every file may use these


def imports(name):
    """(files of this recipe, other modules)"""
    ours, others = set(), set()
    for node in ast.walk(ast.parse(TEXT[name])):
        if isinstance(node, ast.ImportFrom) and node.module == "checkout":
            ours |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module.startswith("checkout."):
            ours.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names = (
                [node.module] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            )
            others |= {n.split(".")[0] for n in names}
    return ours, others


def reach(name):
    """A file and all that it needs, directly or not."""
    found, todo = set(), [name]
    while todo:
        one = todo.pop()
        if one not in found:
            found.add(one)
            todo += imports(one)[0]
    return found


def test_the_tests_load_every_file_anew_and_in_the_right_order():
    """conftest.py empties the memory between two tests. A file it does not know would keep its own."""
    assert sorted(FILES) == sorted(TEXT)
    for n, name in enumerate(FILES):
        assert imports(name)[0] <= set(FILES[:n]), name


@pytest.mark.parametrize("name", sorted(PURE))
def test_the_rules_need_no_aws_and_no_clock(name):
    assert not imports(name)[1] & {"boto3", "botocore", "urllib3", "os", "time", "random", "datetime"}


@pytest.mark.parametrize("name", sorted(set(TEXT) - HANDLERS - PURE - {"undo"}))
def test_the_parts_do_not_know_each_other(name):
    """`stock` does not import `payment`. Only the handlers and `undo` know several parts."""
    assert imports(name)[0] <= SHARED


@pytest.mark.parametrize("name", sorted(set(TEXT) - HANDLERS))
def test_nobody_imports_a_handler(name):
    assert not imports(name)[0] & HANDLERS


# What each function must find in its environment. A shared file brings its variables along: a function that
# is forgotten fails at its first call, and not when it is deployed.
ENVIRONMENT = {
    "app": """BUS CARRIER_URL CUSTOMERS_TABLE ORDERS_TABLE PAYMENT_KEY PAYMENT_URL PRODUCTS_TABLE
        RESERVATIONS_TABLE STOCK_TABLE VOUCHERS_TABLE""",
    "cancel": "BUS ORDERS_TABLE PAYMENT_KEY PAYMENT_URL RESERVATIONS_TABLE STOCK_TABLE VOUCHERS_TABLE",
    "sweep": "ORDERS_TABLE PAYMENT_KEY PAYMENT_URL RESERVATIONS_TABLE STOCK_TABLE VOUCHERS_TABLE",
}


@pytest.mark.parametrize("name", sorted(HANDLERS))
def test_the_variables_of_each_function(name):
    read = {v for file in reach(name) for v in re.findall(r'os\.environ\["(\w+)"\]', TEXT[file])}
    assert read == set(ENVIRONMENT[name].split())
