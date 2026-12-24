"""A function that is called four times for one job. Any step may fail and come again."""

import boto3
import pytest

pytestmark = pytest.mark.mockkit("mocks/partner.json", moto=["secretsmanager"], weather="calm")

STEPS = ["createSecret", "setSecret", "testSecret", "finishSecret"]
VERSION = "11111111-2222-3333-4444-555555555555"
OLD = "old-key"


@pytest.fixture(autouse=True)
def secret():
    client = boto3.client("secretsmanager")
    client.create_secret(Name="partner-key", SecretString=OLD)
    return client


@pytest.fixture
def current(secret):
    """The key every other function gets now."""
    return lambda stage="AWSCURRENT": secret.get_secret_value(SecretId="partner-key", VersionStage=stage)[
        "SecretString"
    ]


@pytest.fixture
def step(run, secret):
    arn = secret.describe_secret(SecretId="partner-key")["ARN"]

    def one(name, version=VERSION, **more):
        return run({"SecretId": arn, "ClientRequestToken": version, "Step": name}, **more)

    return one


@pytest.fixture
def partner(mockkit):
    """`partner(("GET", 401), ("POST", 201), ("GET", 200))`: its answers, one for each request."""

    def answers(*steps):
        paths = {"GET": "/v1/me", "POST": "/v1/keys"}
        stubs = [{"method": m, "path": paths[m], "status": status, "times": 1} for m, status in steps]
        mockkit.load_doc({"http": stubs})

    return answers


GOOD = [("GET", 401), ("POST", 201), ("GET", 200)]  # not known yet, taken, known


def test_all_four_steps(step, partner, current):
    partner(*GOOD)
    for name in STEPS:
        assert current() == OLD  # until the last step
        step(name)
    assert len(current()) == 40
    assert current("AWSPREVIOUS") == OLD


def test_the_partner_gets_the_new_key_with_the_old_one(step, partner, current, mockkit):
    partner(*GOOD)
    for name in STEPS:
        step(name)
    (sent,) = mockkit.verify("POST /v1/keys")
    assert sent.request["json"] == {"key": current()}
    assert sent.request["headers"]["x-api-key"] == OLD


def test_every_step_runs_twice(step, partner, current):
    """The answer of a step can get lost. The partner gets one new key, not two."""
    partner(("GET", 401), ("POST", 201), *[("GET", 200)] * 3)
    for name in STEPS:
        step(name)
        step(name)
    assert len(current()) == 40


def test_the_whole_change_comes_again(step, partner, current):
    """A late repetition must not touch the key that is in use by now."""
    partner(*GOOD)
    for name in STEPS:
        step(name)
    new = current()
    for name in STEPS:
        step(name)
    assert current() == new


@pytest.mark.parametrize("status", [400, 401, 500])
def test_the_partner_refuses_the_new_key(step, partner, current, status):
    partner(("GET", 401), ("POST", status))
    step("createSecret")
    with pytest.raises(RuntimeError, match=f"does not take the new key: {status}"):
        step("setSecret")
    assert current() == OLD


def test_the_new_key_does_not_work(step, partner, current):
    """The last moment to notice it: after `finishSecret` every function would use it."""
    partner(("GET", 401), ("POST", 201), ("GET", 401))
    step("createSecret")
    step("setSecret")
    with pytest.raises(RuntimeError, match="does not work"):
        step("testSecret")
    assert current() == OLD


def test_the_partner_is_down(step, partner):
    """A 503 says nothing about the key, so the function does not go on as if it were a "no"."""
    partner(("GET", 503))
    step("createSecret")
    with pytest.raises(RuntimeError, match="says 503"):
        step("setSecret")


def test_the_next_change_after_one_that_was_given_up(step, partner, current):
    """AWSPENDING is still at the first version. The second one makes a key of its own."""
    partner(*GOOD)
    step("createSecret")
    first = current("AWSPENDING")
    for name in STEPS:
        step(name, version="99999999-2222-3333-4444-555555555555")
    assert current() not in (OLD, first)


def test_the_key_is_not_in_the_log(step, partner, current, capsys, caplog):
    partner(*GOOD)
    for name in STEPS:
        step(name)
    assert current() not in capsys.readouterr().out + caplog.text


def test_the_role_fits(step, partner, to_spare):
    partner(*GOOD)
    for name in STEPS:
        step(name)
    assert to_spare() == []
