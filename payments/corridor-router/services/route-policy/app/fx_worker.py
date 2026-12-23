# Author: Animesh Kumar Dubey
"""FX worker: asks every partner for its rate, measures the spread and shares what it finds.

Every round (a minute by default) it reads the middle rates, asks each partner for a quote per
corridor and compares the spread with the forecast of the FX model. The smoothed difference goes to
Redis for the route policy; every observation goes to Kafka for the analytics store, from which the
next FX model is trained.

Run with:  python -m app.fx_worker
"""

from __future__ import annotations

import json
import logging
import os
import signal
import ssl
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import redis

from app import kafka
from app.features import Context, Route
from app.fx import FxSpreadForecaster, load_forecaster
from app.fx_feed import DRIFT_KEY, ECB_DAILY, RateFeed
from app.resilience import Guard, Unavailable
from app.shared_state import connect
from app.simulator import CORRIDOR_ROUTES, ROUTES
from app.telemetry import setup_logging

log = logging.getLogger("route-policy.fx-worker")

TOPIC = "corridor.fx-observations"
SENDER_ZONE = ZoneInfo("Asia/Kolkata")
TYPICAL_AMOUNT = 1000.0
SMOOTHING = 0.3


class PartnerQuotes:
    """The rate a partner offers now. One breaker per partner, so one dead partner costs nothing."""

    def __init__(self, urls: dict[str, str], client: httpx.Client) -> None:
        self.urls = urls
        self.client = client
        self.guards = {p: Guard(f"quotes-{p}", failures=3, open_for=120, at_once=1) for p in urls}

    def rate(self, partner: str, corridor: str, amount: float) -> float:
        def ask() -> float:
            resp = self.client.get(
                f"{self.urls[partner]}/quotes", params={"corridor": corridor, "amount": amount}
            )
            resp.raise_for_status()
            rate = float(resp.json()["rate"])
            if rate <= 0:
                raise ValueError("the quoted rate is not positive")
            return rate

        return self.guards[partner].call(ask)


class FxWorker:
    def __init__(
        self,
        feed: RateFeed,
        quotes: PartnerQuotes,
        forecaster: FxSpreadForecaster,
        store: redis.Redis,
        producer: kafka.Producer,
        now: Callable[[], datetime] = lambda: datetime.now(SENDER_ZONE),
    ) -> None:
        self.feed = feed
        self.quotes = quotes
        self.forecaster = forecaster
        self.store = store
        self.producer = producer
        self.now = now
        self.stopped = threading.Event()

    def round(self) -> int:
        """Observe every partner once; returns how many quotes were usable."""
        try:
            rates = self.feed.rates()
        except Unavailable as exc:
            log.warning("No FX observations this round: %s", exc)
            return 0
        now = self.now()
        observed = 0
        for corridor, route_ids in CORRIDOR_ROUTES.items():
            ctx = Context(corridor, TYPICAL_AMOUNT, now.hour, now.weekday() < 5)
            routes = [ROUTES[r] for r in route_ids if ROUTES[r].partner in self.quotes.urls]
            forecast = self.forecaster.forecast(ctx, routes)
            for route in routes:
                try:
                    rate = self.quotes.rate(route.partner, corridor, ctx.amount)
                except Unavailable as exc:
                    log.warning("No quote from %s for %s: %s", route.partner, corridor, exc)
                    continue
                mid = rates.mid(corridor)
                spread = (mid - rate) / mid * 1e4
                self._share(corridor, route, spread - forecast[route.route_id].p50, now)
                self._publish(ctx, route, mid, rate, spread, now)
                observed += 1
        return observed

    def _share(self, corridor: str, route: Route, difference: float, now: datetime) -> None:
        name = f"{corridor}|{route.route_id}"
        previous = self.store.hget(DRIFT_KEY, name)
        if previous is not None:
            before = json.loads(previous)[0]
            difference = before + SMOOTHING * (difference - before)
        self.store.hset(DRIFT_KEY, name, json.dumps([round(difference, 3), now.timestamp()]))

    def _publish(
        self, ctx: Context, route: Route, mid: float, rate: float, spread: float, now: datetime
    ) -> None:
        event = {
            "eventId": str(uuid.uuid4()),
            "corridor": ctx.corridor,
            "routeId": route.route_id,
            "partner": route.partner,
            "rail": route.rail,
            "amount": ctx.amount,
            "hour": ctx.hour,
            "weekday": ctx.weekday,
            "midRate": mid,
            "quotedRate": rate,
            "spreadBps": round(spread, 3),
            "occurredAt": now.isoformat(),
        }
        self.producer.produce(
            TOPIC, value=json.dumps(event).encode(), key=route.route_id.encode(), headers={}
        )

    def run(self, every: float) -> None:
        while not self.stopped.is_set():
            started = time.monotonic()
            try:
                log.info("Observed %d quotes", self.round())
                self.producer.flush(5.0)
            except redis.RedisError as exc:
                log.warning("Redis is unavailable, trying again next round: %s", exc)
            self.stopped.wait(max(every - (time.monotonic() - started), 0.0))

    def stop(self, *_args) -> None:
        self.stopped.set()


def partner_client(env: dict[str, str]) -> httpx.Client:
    """Mutual TLS with the same client certificate as the payout API, when one is set."""
    if not env.get("PARTNER_CLIENT_CERT"):
        return httpx.Client(timeout=5.0)
    context = ssl.create_default_context(cafile=env["PARTNER_CA_CERT"])
    context.load_cert_chain(env["PARTNER_CLIENT_CERT"], env["PARTNER_CLIENT_KEY"])
    return httpx.Client(timeout=5.0, verify=context)


def partner_urls(env: dict[str, str]) -> dict[str, str]:
    base = env["PARTNER_BASE_URL"].rstrip("/")
    return {route.partner: f"{base}/{route.partner}" for route in ROUTES.values()}


def main() -> None:
    logs = setup_logging("corridor-fx-worker")
    env = dict(os.environ)
    store = connect(env.get("REDIS_URL", "redis://redis:6379"))
    partners = partner_client(env)
    feed_url = env.get("FX_FEED_URL", ECB_DAILY)
    # The local feed is served by the partner simulator, behind the same mutual TLS.
    feed_client = partners if feed_url.startswith(env["PARTNER_BASE_URL"]) else None
    worker = FxWorker(
        RateFeed(feed_url, store, feed_client),
        PartnerQuotes(partner_urls(env), partners),
        load_forecaster(Path(env.get("FX_MODEL_PATH", "models/fx_forecaster.joblib"))),
        store,
        kafka.producer(),
    )
    signal.signal(signal.SIGTERM, worker.stop)
    worker.run(float(env.get("FX_INTERVAL_SECONDS", "60")))
    if logs is not None:
        logs.shutdown()


if __name__ == "__main__":
    main()
