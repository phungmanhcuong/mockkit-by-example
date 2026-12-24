"""Real tokens: signed here with keys made for the test, checked by the function with their public half."""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.hashes import SHA256
from mockkit import sources

pytestmark = pytest.mark.mockkit("mocks/issuer.json")

KEYS = {kid: generate_private_key(public_exponent=65_537, key_size=2_048) for kid in ("k-1", "k-2")}
NOW = datetime(2026, 12, 24, 20, 0, tzinfo=UTC)
YES = {"isAuthorized": True, "context": {"customer": "ann"}}
NO = {"isAuthorized": False}
KID_IS_A_LIST = base64.urlsafe_b64encode(b'{"alg":"RS256","kid":[]}').decode() + ".e30.e30"


def encode(data):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def number(value):
    return encode(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def public(kid):
    numbers = KEYS[kid].public_key().public_numbers()
    return {
        "kid": kid,
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "n": number(numbers.n),
        "e": number(numbers.e),
    }


@pytest.fixture(autouse=True)
def frozen(mockkit):
    mockkit.clock.set(NOW)
    with mockkit.clock.frozen():
        yield


@pytest.fixture
def issuer(mockkit):
    """`issuer("k-1", times=1)`: the keys it shows. `issuer(status=503)`: it is down."""

    def shows(*kids, **more):
        answer = {"json": {"keys": [public(k) for k in kids]}} if kids else {}
        mockkit.load_doc({"http": [{"path": "/.well-known/jwks.json", **answer, **more}]})

    return shows


@pytest.fixture
def token(mockkit):
    """A good token; the arguments change what it says."""

    def make(kid="k-1", signed_by=None, alg="RS256", **claims):
        good = {"iss": mockkit.url, "aud": "shop", "sub": "ann", "scope": "orders:read"}
        times = {"nbf": NOW.timestamp(), "exp": NOW.timestamp() + 900}
        said = {k: v for k, v in {**good, **times, **claims}.items() if v is not None}
        text = f"{encode({'alg': alg, 'kid': kid})}.{encode(said)}"
        signature = (
            KEYS[signed_by or kid].sign(text.encode(), PKCS1v15(), SHA256()) if alg == "RS256" else b""
        )
        return f"{text}.{encode(signature)}"

    return make


@pytest.fixture
def ask(run):
    def request(token, method="GET"):
        headers = {"authorization": f"Bearer {token}"} if token is not None else {}
        event = sources.http_api(method, "/orders/7", headers=headers, route=f"{method} /orders/{{id}}")
        return run(dict(event, type="REQUEST", identitySource=[headers.get("authorization")])).json()

    return request


def test_a_good_token(ask, issuer, token):
    issuer("k-1")
    assert ask(token()) == YES


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param({"aud": "another-shop"}, id="for-somebody-else"),
        pytest.param({"iss": "https://evil.example"}, id="another-issuer"),
        pytest.param({"exp": NOW.timestamp() - 61}, id="too-old"),
        pytest.param({"exp": None}, id="good-for-ever"),
        pytest.param({"nbf": NOW.timestamp() + 61}, id="not-yet"),
        pytest.param({"scope": "orders:write"}, id="wrong-scope"),
        pytest.param({"scope": "orders:readonly"}, id="a-scope-that-only-looks-like-it"),
        pytest.param({"signed_by": "k-2"}, id="signed-with-another-key"),
        pytest.param({"alg": "none"}, id="not-signed"),
    ],
)
def test_a_bad_token(ask, issuer, token, claims):
    issuer("k-1", lenient=True)
    assert ask(token(**claims)) == NO


def test_a_token_signed_with_our_public_key_as_the_secret(ask, issuer, token, capsys):
    """The classic attack: the token says HS256, and the public key, known to all, is used as the password."""
    issuer("k-1", lenient=True)
    head, body, _ = token(alg="HS256").split(".")
    secret = json.dumps(public("k-1")).encode()
    forged = hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest()
    assert ask(f"{head}.{body}.{encode(forged)}") == NO
    assert "algorithm HS256" in capsys.readouterr().out


@pytest.mark.parametrize("text", [None, "", "abc", "a.b.c", "e30.e30.", "....", KID_IS_A_LIST])
def test_not_a_token(ask, mockkit, text):
    assert ask(text) == NO
    assert mockkit.calls == []  # a stranger's nonsense does not reach the issuer


def test_the_scope_depends_on_the_method(ask, issuer, token):
    issuer("k-1")
    both = token(scope="orders:read orders:write")
    assert [ask(both, "POST"), ask(token(), "POST"), ask(both, "PATCH")] == [YES, NO, NO]


def test_a_token_runs_out(ask, issuer, token, mockkit):
    issuer("k-1")
    old = token()
    mockkit.clock.advance(minutes=15, seconds=59)
    assert ask(old) == YES  # one minute for clocks that differ
    mockkit.clock.advance(seconds=1)
    assert ask(old) == NO


def test_the_keys_are_asked_for_once_an_hour(ask, issuer, token, mockkit):
    issuer("k-1")
    late = token(exp=NOW.timestamp() + 9_999)
    for _ in range(5):
        ask(late)
    mockkit.verify("GET /.well-known/jwks.json", times=1)
    mockkit.clock.advance(minutes=61)
    assert ask(late) == YES
    mockkit.verify("GET /.well-known/jwks.json", times=2)


def test_a_new_key(ask, issuer, token, mockkit):
    """The issuer signs with k-2 from now on. The function does not wait an hour to learn that."""
    issuer("k-1", times=1)
    issuer("k-1", "k-2")
    assert ask(token()) == YES
    mockkit.clock.advance(minutes=2)
    assert ask(token("k-2")) == YES


def test_unknown_keys_do_not_flood_the_issuer(ask, issuer, token, mockkit):
    """Everybody can write any key id into a token."""
    issuer("k-1")
    assert [ask(token("k-2")) for _ in range(20)] == [NO] * 20
    mockkit.verify("GET /.well-known/jwks.json", times=1)


@pytest.mark.parametrize(
    "outage",
    [{"status": 503}, {"fault": "connection_reset"}, {"text": "<html>"}, {"json": {"keys": []}}],
)
def test_the_issuer_is_down(ask, issuer, token, mockkit, outage):
    """The old keys still work for a day. Then the function fails: a 500 for the caller, not a "no"."""
    issuer("k-1", times=1)
    issuer(**outage)
    late = token(exp=NOW.timestamp() + 999_999)
    assert ask(late) == YES
    mockkit.clock.advance(hours=23)
    assert ask(late) == YES
    mockkit.clock.advance(hours=2)
    with pytest.raises(RuntimeError, match="cannot be reached"):
        ask(late)


def test_the_token_is_not_in_the_log(ask, issuer, token, capsys):
    issuer("k-1")
    bad = token(aud="another-shop")
    ask(bad)
    text = capsys.readouterr().out
    assert "a token for somebody else" in text
    assert bad.split(".")[2] not in text
