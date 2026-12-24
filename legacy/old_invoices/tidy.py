"""app.py after the first cleaning. It does the same, also what is odd: the old tests can only check a
cleaning that changes nothing else."""

import json
import os
import time
import uuid
from datetime import datetime
from typing import Any

import boto3
import urllib3

from old_invoices.fees import late_fee

BANK = "https://pay.oldbank.example/v1/charges"
TRIES = 3
last_error: Any = None
_customers: dict[str, Any] = {}


def table(name: str) -> Any:
    return boto3.resource("dynamodb").Table(name)


def customer(pk: str) -> Any:
    if pk not in _customers:
        _customers[pk] = table("customers").get_item(Key={"pk": pk}).get("Item")
    return _customers[pk]


def charge(invoice: str, amount: float) -> int:
    """The status the bank answers with. It is asked again only when it is busy."""
    for attempt in range(1, TRIES + 1):
        body = json.dumps({"ref": str(uuid.uuid4()), "invoice": invoice, "amount": round(amount, 2)})
        headers = {"Content-Type": "application/json"}
        status = urllib3.PoolManager().request("POST", BANK, body=body, headers=headers, retries=False).status
        if status != 503 or attempt == TRIES:
            break
        time.sleep(2)
    return status


def bill(invoice: dict[str, Any], today: datetime, force: bool) -> tuple[str, float]:
    """One invoice: what became of it ("ok", "skip", or the bank's status) and the money."""
    if invoice["status"] == "PAID" or invoice.get("hold"):
        return "skip", 0
    who = customer(invoice["customer"])
    days = (today - datetime.strptime(invoice["due"], "%Y-%m-%d")).days
    amount = float(invoice["amount"])
    if days <= 0 and not force:
        return "skip", 0
    fee = late_fee(amount, days, vip=bool(who.get("vip")), country=who["country"])
    status = charge(invoice["pk"], amount + fee)
    if status != 200:
        return str(status), 0
    table(os.environ["INVOICES_TABLE"]).update_item(
        Key={"pk": invoice["pk"]},
        UpdateExpression="SET #s = :s, fee = :f",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "PAID", ":f": str(fee)},
    )
    return "ok", amount + fee


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    global last_error
    now = datetime.now()
    done: dict[str, Any] = {"ok": 0, "skip": 0, "err": 0, "sum": 0}
    lines = []
    for invoice in table(os.environ["INVOICES_TABLE"]).scan()["Items"]:
        try:
            what, money = bill(invoice, now, bool(event.get("force")))
            if what == "ok":
                done["sum"] += money
                lines.append(f"{invoice['pk']};{customer(invoice['customer'])['name']};{money:.2f}")
        except Exception as e:
            print("ERROR", e)
            what, last_error = "err", str(e)
        if what not in done:
            what, last_error = "err", int(what)
        done[what] += 1
    if lines:
        bucket = os.environ.get("REPORT_BUCKET", "reports")
        key = f"invoices/{now:%Y%m%d}.csv"
        boto3.client("s3").put_object(Bucket=bucket, Key=key, Body="\n".join(lines))
    return {**done, "last_error": last_error}
