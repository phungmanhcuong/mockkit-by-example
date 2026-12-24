"""Decides who may call an API: a Lambda authorizer that checks the signature of a token (JWT, RS256).

The public keys come from the company that signs the tokens. They are kept in memory, because this function
runs before every request, and they change now and then. A token is a text from a stranger: neither its
algorithm nor its address of the keys is believed.
"""

import base64
import json
import os
import time
from typing import Any

import urllib3
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
from cryptography.hazmat.primitives.hashes import SHA256

LEEWAY_S = 60  # the clocks of two companies differ a little
FRESH_S = 3_600  # after an hour the keys are asked for again
STALE_S = 86_400  # when that fails, the old ones may be used for a day
PAUSE_S = 60  # an unknown key id leads to one question a minute, not to one for each request
SCOPES = {"GET": "orders:read", "POST": "orders:write", "DELETE": "orders:write"}

http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=1, read=2), retries=False)
keys: dict[str, Any] = {}
asked: float = float("-inf")  # when we last tried to get the keys
loaded: float = float("-inf")  # when we last got them


class Denied(Exception):
    pass


def number(text: str) -> int:
    return int.from_bytes(decode(text), "big")


def decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load() -> None:
    global asked, loaded
    asked = time.time()
    try:
        answer = http.request("GET", os.environ["ISSUER"] + "/.well-known/jwks.json")
        found = answer.json()["keys"] if answer.status == 200 else None
    except (urllib3.exceptions.HTTPError, ValueError, KeyError):
        found = None
    if found:  # an empty list would lock everybody out: it is taken for an outage
        fit = [k for k in found if k.get("kty") == "RSA" and k.get("use", "sig") == "sig"]
        keys.clear()
        keys.update({k["kid"]: RSAPublicNumbers(number(k["e"]), number(k["n"])).public_key() for k in fit})
        loaded = time.time()


def key(kid: str) -> Any:
    now = time.time()
    old = now - loaded > FRESH_S
    if (old or kid not in keys) and now - asked > PAUSE_S:
        load()
    if time.time() - loaded > STALE_S:
        raise RuntimeError("no keys: the issuer cannot be reached")  # a 500: it is not the caller's fault
    if kid not in keys:
        raise Denied("unknown key")
    return keys[kid]


def check(token: str) -> dict[str, Any]:
    """What the token says, if it is signed by the issuer, for us, and still good."""
    try:
        head, body, signature = token.split(".")
        header, claims, signed = json.loads(decode(head)), json.loads(decode(body)), decode(signature)
        algorithm, kid = header["alg"], header["kid"]
    except (ValueError, KeyError, TypeError):
        raise Denied("not a token") from None
    if not isinstance(kid, str):
        raise Denied("not a token")
    if algorithm != "RS256":  # "none", or HS256 with our public key as the secret
        raise Denied(f"algorithm {algorithm}")
    try:
        key(kid).verify(signed, f"{head}.{body}".encode(), PKCS1v15(), SHA256())
    except InvalidSignature:
        raise Denied("wrong signature") from None
    now, audience = time.time(), claims.get("aud")
    if claims.get("iss") != os.environ["ISSUER"]:
        raise Denied("another issuer")
    if os.environ["AUDIENCE"] not in (audience if isinstance(audience, list) else [audience]):
        raise Denied("a token for somebody else")
    if not claims.get("exp", 0) + LEEWAY_S > now >= claims.get("nbf", 0) - LEEWAY_S:
        raise Denied("too old or too new")
    return dict(claims)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """The simple answer of an HTTP API authorizer. `context` reaches the function behind it."""
    method = event["requestContext"]["http"]["method"]
    scheme, _, token = event["headers"].get("authorization", "").partition(" ")
    try:
        if scheme.lower() != "bearer":
            raise Denied("no token")
        claims = check(token)
        if SCOPES.get(method) not in claims.get("scope", "").split():
            raise Denied(f"no scope for {method}")
    except Denied as e:
        print(json.dumps({"denied": str(e), "path": event["rawPath"]}))  # never the token
        return {"isAuthorized": False}
    return {"isAuthorized": True, "context": {"customer": claims["sub"]}}
