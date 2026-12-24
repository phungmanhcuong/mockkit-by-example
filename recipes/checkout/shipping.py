"""What the parcel costs: the carrier's web API knows. When it is down, our own table is good enough."""

import json
import os
import time
from typing import Any

import urllib3

from checkout.errors import Problem

OWN_TABLE = {
    "DE": 590,
    "SG": 1_290,
    "US": 1_490,
}  # cents up to a kilogram; every further one costs half of it
REST_S = 30  # after a failure the carrier is not asked for so long: each customer would wait two seconds

http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=1, read=1), retries=False)
down_until = 0.0  # kept in memory between calls of the function


class NotServed(Problem):
    status = 422


def cost(country: str, grams: int) -> int:
    global down_until
    if time.time() >= down_until:
        try:
            query = {"country": country, "grams": str(grams)}
            answer = http.request("GET", os.environ["CARRIER_URL"] + "/rates", fields=query)
            if answer.status == 404:
                raise NotServed(f"the carrier does not go to {country}")
            if answer.status == 200:
                return int(answer.json()["cents"])
            trouble: Any = answer.status
        except (urllib3.exceptions.HTTPError, ValueError, KeyError, TypeError) as e:
            trouble = type(e).__name__
        down_until = time.time() + REST_S
        print(json.dumps({"carrier": str(trouble), "used": "own table"}))
    more = max(0, -(-grams // 1_000) - 1)  # started kilograms after the first
    return OWN_TABLE[country] + more * OWN_TABLE[country] // 2
