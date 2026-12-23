"""G: a step failed. Take back the refund, then give the claim to a person."""

from typing import Any

from . import payment, store


def handler(event: dict[str, Any], context: object) -> None:
    job = event["claim"]
    match event["step"]:
        case "refund":
            payment.cancel(job["reference"])
        case "claim":
            store.change(
                job["id"],
                {"status": store.REVIEW, "reasons": [event["reason"]]},
                only=(store.APPROVED, store.REFUNDING),
                attempt=job["attempt"],
                remove=("token", "refund"),
            )
        case step:
            raise ValueError(step)
