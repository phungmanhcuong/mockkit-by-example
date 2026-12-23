"""C: Textract is done. Decide on the claim, and start the refund of an approved one."""

import json
from collections.abc import Iterator
from typing import Any

import boto3

from . import news, rules, store


def handler(event: dict[str, Any], context: object) -> None:
    for record in event["Records"]:
        job = json.loads(record["Sns"]["Message"])
        _decide(job["JobTag"], job["JobId"], job["Status"])


def _decide(claim_id: str, job_id: str, status: str) -> None:
    claim = store.get(claim_id)
    if claim is None:
        raise LookupError(f"no claim {claim_id}")
    if claim["status"] == store.OPEN:
        receipt = rules.read(_lines(job_id)) if status == "SUCCEEDED" else None
        found = rules.decide(claim, receipt)
        values = {"reasons": list(found.reasons), "refund_cents": found.refund_cents}
        if found.status == rules.APPROVED:
            claim = store.approve(claim_id, store.OPEN, values)
        else:
            claim = store.change(claim_id, {**values, "status": found.status}, only=(store.OPEN,))
        if claim is None:
            return  # another delivery was faster, and goes on
    # from here also when the news comes again: the first run may have stopped in between
    if claim["status"] == store.APPROVED:
        store.start_refund(claim)
    elif claim["status"] in (store.REJECTED, store.REVIEW):
        news.publish(claim["status"].lower(), claim_id, reasons=claim["reasons"])


def _lines(job_id: str) -> Iterator[tuple[str, float]]:
    textract = boto3.client("textract")
    more: dict[str, str] = {}
    while True:
        page = textract.get_document_text_detection(JobId=job_id, **more)
        for block in page.get("Blocks", []):
            if block["BlockType"] == "LINE":
                yield block["Text"], block["Confidence"]
        if "NextToken" not in page:
            return
        more = {"NextToken": page["NextToken"]}
