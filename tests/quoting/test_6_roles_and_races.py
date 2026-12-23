"""Each function with its own role, and several of them at the same moment."""

import copy

import pytest
import quotes_roles
from botocore.exceptions import ClientError
from roles import actions

pytestmark = pytest.mark.mockkit("mocks/world.json", weather="calm")

KETTLE = {"lines": [{"sku": "kettle", "qty": 1}]}
QUOTE = {"id": "q-1", "version": 1, "country": "DE", "lines": [], "net_cents": 1, "tax_cents": 0}
# Lambda uses these, not our code: it writes the logs, and puts a note into the queue when all tries failed
LAMBDAS_OWN = {"logs:CreateLogStream", "logs:PutLogEvents", "sqs:SendMessage"}


@pytest.fixture
def work(run, ask, real, mockkit, old_quotes):
    """`work(name, role)`: the whole work of a function with this role, and whether all of it was done."""

    def reprice(role):
        old_quotes(3)
        real("discount", lenient=True)

        def tax(request):  # slow, so that `reprice` has to call itself too
            mockkit.clock.advance(seconds=50)
            return {"Payload": {"tax_cents": 798}}

        mockkit.answer("lambda.Invoke", tax, match={"FunctionName": "tax:live"}, lenient=True)
        run("reprice", {}, timeout=199, policy=role)
        return True

    def quote(role):
        real("discount", "tax:live")
        return ask(("kettle", 1), policy=role).status == 200

    works = {
        "tax": lambda role: run("tax", {"country": "DE", "net_cents": 1}, policy=role),
        "discount": lambda role: run("discount", KETTLE, policy=role),
        "audit": lambda role: run("audit", QUOTE, policy=role) is None,
        "quote": quote,
        "reprice": reprice,
    }
    return lambda name, role: works[name](role)


@pytest.mark.parametrize("name", ["tax", "discount", "audit", "quote", "reprice"])
def test_the_role_is_enough_and_has_nothing_to_spare(work, mockkit, name):
    assert work(name, quotes_roles.policy(name))
    mine = [line.split() for line in mockkit.unused_permissions() if line.startswith(f"{name}: ")]
    assert {action for _, action, *_ in mine} <= LAMBDAS_OWN


def without(name, sid):
    role = copy.deepcopy(quotes_roles.policy(name))
    role["Statement"] = [s for s in role["Statement"] if s["Sid"] != sid]
    return role


NEEDED = [
    (name, s["Sid"])
    for name in ("discount", "audit", "reprice")
    for s in quotes_roles.policy(name)["Statement"]
    if not set(actions(s)) <= LAMBDAS_OWN
]


@pytest.mark.parametrize(("name", "sid"), NEEDED)
def test_one_permission_is_missing(work, name, sid):
    """Each is taken away in turn. The message names the role and the action."""
    with pytest.raises(ClientError, match=rf"assumed-role/.*/{name} is not authorized to perform"):
        work(name, without(name, sid))


def test_quote_may_not_ask_for_a_price(ask):
    assert ask(("kettle", 1), policy=without("quote", "Price")).status == 503


def test_quote_may_not_call_audit(ask, real, saved, caplog):
    """The customer has the price, so only the log tells."""
    real("discount", "tax:live")
    assert ask(("kettle", 1), policy=without("quote", "Record")).status == 200
    assert "is not on record" in caplog.text
    assert f"lambda:InvokeFunction on resource: {quotes_roles.NAMES['audit_arn']}" in caplog.text


@pytest.mark.parametrize("resource", ["function:tax", "function:tax:beta", "function:tax:1"])
def test_the_right_function_and_the_wrong_alias(ask, real, resource):
    """A role for `tax` is none for `tax:live`: AWS compares the whole name."""
    role = quotes_roles.policy("quote")
    discount, _ = role["Statement"][0]["Resource"]
    role["Statement"][0]["Resource"] = [discount, quotes_roles.ARN.format("lambda", resource)]
    real("discount")
    assert ask(("kettle", 1), policy=role).status == 503


def test_b_cannot_borrow_the_role_of_a(ask, real):
    """`quote` may call functions, `discount` may read prices. One role for both would hide a permission that
    `discount` lacks."""
    real("discount", policy=without("discount", "Prices"))
    assert ask(("kettle", 1)).status == 502


# --- at the same moment


def test_ten_customers_at_once(ask, real, mockkit, saved, asked, run):
    real("discount", "tax:live")
    answers = mockkit.together(10, lambda n: ask(("kettle", n + 1)).json())
    assert [a["net_cents"] for a in answers[:9]] == [4_200 * (n + 1) for n in range(9)]
    assert len({a["id"] for a in answers}) == 10
    for event in asked("audit"):
        run("audit", event)
    assert len(saved()) == 10


@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_two_versions_at_once(run, mockkit, saved, order):
    """The table decides, not the code: whichever comes first, the newer one stays."""
    mockkit.together(2, lambda n: run("audit", {**QUOTE, "version": order[n]}))
    assert saved()["q-1"]["version"] == 2


def test_the_same_event_in_five_functions(run, mockkit, saved):
    mockkit.together(5, lambda n: run("audit", QUOTE))
    assert saved() == {"q-1": QUOTE}
