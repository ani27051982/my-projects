# Author: Animesh Kumar Dubey
"""Simulated FX: middle rates that move a little during the day, and what each partner quotes."""

from __future__ import annotations

import math
from datetime import datetime

# Units per euro; illustrative, close to real levels.
START = {"USD": 1.17, "GBP": 0.87, "SGD": 1.51, "INR": 105.0}
AED_PER_USD = 3.6725
SPREAD_BPS = {
    "atlas-bank": 25.0,
    "harbor-fx": 45.0,
    "summit-rails": 35.0,
    "meridian-pay": 30.0,
    "orbit-wallet": 55.0,
}


def per_euro(now: datetime) -> dict[str, float]:
    minute = now.hour * 60 + now.minute
    rates = {
        currency: round(rate * (1 + 0.001 * math.sin(minute / 97 + i)), 6)
        for i, (currency, rate) in enumerate(START.items())
    }
    return {"EUR": 1.0, **rates, "AED": rates["USD"] * AED_PER_USD}


def spread_bps(partner: str, corridor: str, amount: float, now: datetime) -> float:
    """Wider at night, before Europe opens, and on weekends for thinner markets."""
    spread = SPREAD_BPS[partner]
    if now.hour < 6 or now.hour >= 22:
        spread += 10
    if corridor in ("INR-EUR", "INR-GBP") and 6 <= now.hour < 9:
        spread += 12
    if corridor in ("INR-AED", "INR-SGD") and now.weekday() >= 5:
        spread += 10
    if amount > 20_000:
        spread -= 6
    return spread + 3 * math.sin(now.minute / 7)


def quote(partner: str, corridor: str, amount: float, now: datetime) -> float:
    """Raises KeyError for a currency nobody offers."""
    source, target = corridor.split("-")
    rates = per_euro(now)
    mid = rates[target] / rates[source]
    return mid * (1 - spread_bps(partner, corridor, amount, now) / 1e4)


def feed_xml(now: datetime) -> str:
    """The rate table in the European Central Bank's format, which has no dirham."""
    cubes = "".join(
        f"<Cube currency='{c}' rate='{r}'/>"
        for c, r in per_euro(now).items()
        if c not in ("EUR", "AED")
    )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<gesmes:Envelope xmlns:gesmes='http://www.gesmes.org/xml/2002-08-01' "
        "xmlns='http://www.ecb.int/vocabulary/2002-08-01/eurofxref'>"
        f"<Cube><Cube time='{now.date()}'>{cubes}</Cube></Cube></gesmes:Envelope>"
    )
