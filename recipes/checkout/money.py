"""Whole cents. No other file rounds."""


def percent(cents: int, rate: int) -> int:
    """`rate` percent, half a cent rounded up. Never through a float: 0.29 * 100 is 28.999999999999996."""
    return (cents * rate + 50) // 100


def included_tax(cents: int, rate: int) -> int:
    """The tax inside a price that has it already."""
    return (cents * rate * 2 + 100 + rate) // (2 * (100 + rate))


def spread(cents: int, over: list[int]) -> list[int]:
    """Split an amount in the proportion of `over`, to the last cent: three thirds of 1.00 are 34, 33 and
    33."""
    whole = sum(over)
    if whole == 0:
        return [0] * len(over)
    parts = [cents * part // whole for part in over]
    first = sorted(range(len(over)), key=lambda n: (-(cents * over[n] % whole), n))
    for n in first[: cents - sum(parts)]:
        parts[n] += 1
    return parts
