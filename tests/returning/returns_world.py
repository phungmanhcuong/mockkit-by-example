"""One claim, the key agreed with the provider, and a transaction that DynamoDB refuses."""

ID = "0bf2d7f1-d9f7-5fe0-b3a2-b6610e1e7a89"
KEY = b"agreed with the provider"


def cancelled(*reasons: str) -> dict:
    """The error of a transaction: one reason for each of its writes, in their order."""
    return {
        "code": "TransactionCanceledException",
        "message": f"Transaction cancelled [{', '.join(reasons)}]",
        "extra": {"CancellationReasons": [{"Code": r} for r in reasons]},
    }
