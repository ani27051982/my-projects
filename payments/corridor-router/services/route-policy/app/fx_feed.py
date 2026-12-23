# Author: Animesh Kumar Dubey
"""Live FX: middle rates from a feed, and how far partner spreads are from the forecast right now.

The feed is any address that answers in the European Central Bank's daily format, by default the
ECB's own. The ECB publishes once a day, which is fine for a first estimate; a paid intraday feed in
the same format gives tighter numbers. The FX worker (app/fx_worker.py) compares every partner's
quote with the middle rate and stores the smoothed difference from the forecast in Redis. The route
policy adds that difference to its forecast, so a partner that widens its spread at noon looks
expensive at noon and not after the next training run.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx
import redis
from defusedxml import ElementTree

from app.fx import SpreadForecast
from app.resilience import Guard, Unavailable

log = logging.getLogger("route-policy.fx")

ECB_DAILY = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
AED_PER_USD = 3.6725  # the dirham is pegged to the dollar, and the ECB does not publish it
RATES_KEY = "corridor:fx:rates"
DRIFT_KEY = "corridor:fx:drift"
MAX_RATE_AGE_DAYS = 5  # a long weekend


@dataclass(frozen=True)
class Rates:
    """Middle rates as units per euro."""

    per_euro: dict[str, float]
    day: date

    def mid(self, corridor: str) -> float:
        source, target = corridor.split("-")
        return self.per_euro[target] / self.per_euro[source]


def parse_rates(xml: bytes) -> Rates:
    root = ElementTree.fromstring(xml)
    per_euro = {"EUR": 1.0}
    day = None
    for cube in root.iter():
        if "time" in cube.attrib:
            day = date.fromisoformat(cube.attrib["time"])
        if "currency" in cube.attrib:
            rate = float(cube.attrib["rate"])
            if rate <= 0:
                raise ValueError(f"rate for {cube.attrib['currency']} is not positive")
            per_euro[cube.attrib["currency"]] = rate
    if day is None or "INR" not in per_euro:
        raise ValueError("this is not a rate table with a date and the rupee")
    if "USD" in per_euro:
        per_euro.setdefault("AED", per_euro["USD"] * AED_PER_USD)
    return Rates(per_euro, day)


class RateFeed:
    """Reads the feed, and falls back to the last good table in Redis."""

    def __init__(
        self,
        url: str,
        store: redis.Redis,
        client: httpx.Client | None = None,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        self.url = url
        self.store = store
        self.client = client or httpx.Client(timeout=5.0)
        self.guard = Guard("fx-feed", failures=3, open_for=300, at_once=1)
        self.today = today

    def rates(self) -> Rates:
        """Raises Unavailable when neither the feed nor a recent copy can be used."""
        try:
            rates = self.guard.call(self._fetch)
            saved = {"day": rates.day.isoformat(), "per_euro": rates.per_euro}
            self.store.set(RATES_KEY, json.dumps(saved))
        except Unavailable as exc:
            log.warning("FX feed unavailable, using the stored rates: %s", exc)
            stored = self.store.get(RATES_KEY)
            if stored is None:
                raise
            saved = json.loads(stored)
            rates = Rates(saved["per_euro"], date.fromisoformat(saved["day"]))
        if (self.today() - rates.day).days > MAX_RATE_AGE_DAYS:
            raise Unavailable(f"the newest rates are from {rates.day}")
        return rates

    def _fetch(self) -> Rates:
        resp = self.client.get(self.url)
        resp.raise_for_status()
        try:
            return parse_rates(resp.content)
        except ElementTree.ParseError as exc:
            raise ValueError("the feed did not answer with XML") from exc


class LiveSpread:
    """The correction the route policy adds to its spread forecast."""

    def __init__(
        self,
        client: redis.Redis,
        read_every: float = 5.0,
        max_age: float = 900.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.read_every = read_every
        self.max_age = max_age
        self.clock = clock
        self.read_at = float("-inf")
        self.drift: dict[str, tuple[float, float]] = {}

    def adjust(self, corridor: str, forecasts: dict[str, SpreadForecast]) -> dict:
        now = self.clock()
        if now - self.read_at >= self.read_every:
            self.read_at = now
            try:
                raw = self.client.hgetall(DRIFT_KEY)
                self.drift = {k.decode(): tuple(json.loads(v)) for k, v in raw.items()}
            except redis.RedisError as exc:
                log.warning("Live spreads unavailable, keeping the last ones: %s", exc)
        out = {}
        for route_id, forecast in forecasts.items():
            shift, at = self.drift.get(f"{corridor}|{route_id}", (0.0, now))
            if now - at > self.max_age:
                shift = 0.0
            p50 = max(forecast.p50 + shift, 0.0)
            out[route_id] = SpreadForecast(p50, max(forecast.p90 + shift, p50))
        return out
