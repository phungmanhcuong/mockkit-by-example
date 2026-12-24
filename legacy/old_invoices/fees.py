"""The rules of the late fee, cut out of app.py. They call nothing: each one is a line in fees.cases.json."""


def late_fee(amount: float, days: int, *, vip: bool, country: str) -> float:
    if vip:
        fee: float = 5 if days > 30 else 0
    elif days > 60:
        fee = max(amount * 0.1, 25)
    elif days > 30:
        fee = max(amount * 0.05, 10)
    else:
        fee = 5 if days > 7 else 0
    return min(fee, 40) if country == "DE" else fee  # by law, see the mail from 2019
