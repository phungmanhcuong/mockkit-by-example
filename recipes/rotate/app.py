"""Changes the API key of a partner: a rotation function of AWS Secrets Manager.

Secrets Manager calls it four times, one step each, and repeats a step that failed. So every step must be
able to run twice, and until the last one everybody still gets the old key. AWSCURRENT is the key in use,
AWSPENDING the next one.
"""

import json
import os
from functools import cache
from typing import Any

import boto3
import urllib3

http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=2, read=5), retries=False)


@cache
def secrets() -> Any:
    return boto3.client("secretsmanager")


def read(secret: str, stage: str, version: str | None = None) -> str:
    which = {"VersionId": version} if version else {}
    return str(secrets().get_secret_value(SecretId=secret, VersionStage=stage, **which)["SecretString"])


def works(key: str) -> bool:
    """Whether the partner knows this key. Any other trouble is an error: "I do not know" is not "no"."""
    answer = http.request("GET", os.environ["PARTNER_URL"] + "/v1/me", headers={"x-api-key": key})
    if answer.status not in (200, 401):
        raise RuntimeError(f"the partner says {answer.status}")
    return answer.status == 200


def create(secret: str, version: str) -> None:
    """Make the next key, if it was not made before: a second one would not be the one the partner gets."""
    try:
        read(secret, "AWSPENDING", version)
    except secrets().exceptions.ResourceNotFoundException:
        new = secrets().get_random_password(PasswordLength=40, ExcludePunctuation=True)["RandomPassword"]
        secrets().put_secret_value(
            SecretId=secret, ClientRequestToken=version, SecretString=new, VersionStages=["AWSPENDING"]
        )


def put(secret: str, version: str) -> None:
    """Tell the partner the next key, with the one in use. The partner takes both until the next change."""
    new = read(secret, "AWSPENDING", version)
    if works(new):
        return
    body = json.dumps({"key": new}).encode()
    headers = {"x-api-key": read(secret, "AWSCURRENT"), "content-type": "application/json"}
    answer = http.request("POST", os.environ["PARTNER_URL"] + "/v1/keys", body=body, headers=headers)
    if answer.status != 201:
        raise RuntimeError(f"the partner does not take the new key: {answer.status}")


def test(secret: str, version: str) -> None:
    if not works(read(secret, "AWSPENDING", version)):
        raise RuntimeError("the new key does not work")


def finish(secret: str, version: str) -> None:
    """From here on everybody gets the new key. The old one stays readable as AWSPREVIOUS."""
    stages = secrets().describe_secret(SecretId=secret)["VersionIdsToStages"]
    current = next(v for v, names in stages.items() if "AWSCURRENT" in names)
    secrets().update_secret_version_stage(
        SecretId=secret, VersionStage="AWSCURRENT", MoveToVersionId=version, RemoveFromVersionId=current
    )


STEPS = {"createSecret": create, "setSecret": put, "testSecret": test, "finishSecret": finish}


def handler(event: dict[str, Any], context: Any) -> None:
    secret, version = event["SecretId"], event["ClientRequestToken"]
    stages = secrets().describe_secret(SecretId=secret)["VersionIdsToStages"]
    if "AWSCURRENT" in stages.get(version, []):
        return  # this change is done already
    STEPS[event["Step"]](secret, version)
