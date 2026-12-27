"""Live METAR and NOTAM fetchers for the ingest-service, behind one small interface, and a poller that
publishes what they return as wx.observation.v1 and notam.raw.v1.

Every HTTP fetch is guarded: a token-bucket rate limiter (the Aviation Weather Center allows 100 requests a
minute), retry with back-off and full jitter on timeouts, transport errors, 429 and 5xx, a circuit breaker
and a bulkhead. While a source's circuit is open the poller skips it, counts the cycle as unavailable and
carries on with the other source; the replay feed is never affected.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from crewops.common.bus import Bus, DeliveryError
from crewops.common.resilience import (
    Bulkhead,
    CircuitBreaker,
    Policy,
    RateLimiter,
    ResilienceError,
    Retry,
    RetryableError,
    breakers_of,
)
from crewops.common.telemetry import Metrics
from crewops.ingest import metar
from crewops.ingest.replay import WX_TOPIC

log = logging.getLogger(__name__)
NOTAM_TOPIC = "notam.raw.v1"
AWC_URL = "https://aviationweather.gov/api/data"


class SourceError(RuntimeError):
    """A source answered with something unusable."""


class TransientSourceError(SourceError, RetryableError):
    """A failure worth another attempt: timeout, transport error, 429 or 5xx."""


class WeatherSource(Protocol):
    name: str

    def fetch(self, stations: list[str]) -> list[dict[str, Any]]:
        """wx.observation.v1 payloads (without event_id and occurred_at, which the poller adds)."""
        ...


class NotamSource(Protocol):
    name: str

    def fetch(self, stations: list[str]) -> list[dict[str, Any]]:
        """Dicts with notam_id, station and text."""
        ...


def metar_time(day: int, hour: int, minute: int, now: datetime) -> datetime:
    """A METAR's ddhhmmZ stamp as a UTC time: this month, or last month when the day is still ahead."""
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if day > now.day:
        month_start = (month_start - timedelta(days=1)).replace(day=1)
    return month_start + timedelta(days=day - 1, hours=hour, minutes=minute)


def observation(raw: str, now: datetime) -> dict[str, Any] | None:
    """A wx.observation.v1 payload from one METAR line, or None when the line has no station or time."""
    fields = metar.decode(raw)
    if not fields["station"] or "day" not in fields:
        return None
    at = metar_time(fields["day"], fields["hour"], fields["minute"], now)
    return {
        "station": fields["station"],
        "observed_at": at.isoformat(),
        **{k: fields[k] for k in ("temp_c", "wind_kt", "gust_kt", "visibility_mi", "precip_in")},
        "raw": raw.strip(),
    }


class HttpFetcher:
    """httpx client behind rate limiter, retry, circuit breaker and bulkhead."""

    def __init__(
        self,
        name: str,
        base_url: str,
        timeout: float = 10.0,
        metrics: Metrics | None = None,
        transport: httpx.BaseTransport | None = None,
        rate_per_min: float = 100.0,
        retries: int = 2,
        breaker: CircuitBreaker | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.name = name
        self.http = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "crewops-ingest"},
        )
        kwargs: dict[str, Any] = {"sleep": sleep} if sleep is not None else {}
        self.limiter = RateLimiter(
            name,
            rate=rate_per_min / 60.0,
            burst=max(int(rate_per_min // 10), 1),
            max_wait=timeout,
            metrics=metrics,
            **kwargs,
        )
        self.breaker = breaker or CircuitBreaker(
            name, failure_threshold=3, reset_timeout=60.0, failure_on=(TransientSourceError,), metrics=metrics
        )
        self.guard = Policy(
            breaker=self.breaker,
            bulkhead=Bulkhead(name, max_concurrent=4, metrics=metrics),
            retry=Retry(
                max_attempts=retries + 1,
                base_delay=1.0,
                max_delay=20.0,
                retry_on=(TransientSourceError,),
                name=name,
                metrics=metrics,
                **kwargs,
            ),
        )

    @property
    def breakers(self) -> list[CircuitBreaker]:
        return [self.breaker]

    def _get_once(self, path: str, params: dict[str, Any]) -> httpx.Response:
        self.limiter.acquire()
        try:
            response = self.http.get(path, params=params)
        except httpx.TimeoutException:
            raise TransientSourceError(f"{self.name}: timeout") from None
        except httpx.TransportError as exc:
            raise TransientSourceError(f"{self.name}: transport error: {exc}") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise TransientSourceError(f"{self.name}: HTTP {response.status_code}")
        if response.status_code >= 400:
            raise SourceError(f"{self.name}: HTTP {response.status_code}")
        return response

    def get(self, path: str, params: dict[str, Any]) -> httpx.Response:
        return self.guard.call(self._get_once, path, params)

    def close(self) -> None:
        self.http.close()


class AwcMetarFetcher(HttpFetcher):
    """Current METARs from the Aviation Weather Center Data API (GET /metar?ids=...&format=raw)."""

    def __init__(
        self, base_url: str = AWC_URL, clock: Callable[[], datetime] = lambda: datetime.now(UTC), **kwargs: Any
    ) -> None:
        super().__init__("metar-source", base_url, **kwargs)
        self.clock = clock

    def fetch(self, stations: list[str]) -> list[dict[str, Any]]:
        if not stations:
            return []
        text = self.get("/metar", {"ids": ",".join(stations), "format": "raw"}).text
        now = self.clock()
        return [obs for line in text.splitlines() if line.strip() and (obs := observation(line, now)) is not None]


class HttpNotamFetcher(HttpFetcher):
    """A NOTAM feed that answers GET /notams?icao=... with a JSON list of {notam_id, station, text}."""

    def __init__(self, base_url: str, **kwargs: Any) -> None:
        super().__init__("notam-source", base_url, **kwargs)

    def fetch(self, stations: list[str]) -> list[dict[str, Any]]:
        try:
            items = self.get("/notams", {"icao": ",".join(stations)}).json()
        except ValueError as exc:
            raise SourceError(f"notam-source: not JSON: {exc}") from None
        if not isinstance(items, list):
            raise SourceError("notam-source: expected a JSON list")
        out = []
        for item in items:
            notam_id, station, text = (
                item.get("notam_id") or item.get("id"),
                item.get("station") or item.get("icao"),
                item.get("text"),
            )
            if notam_id and station and text:
                out.append({"notam_id": str(notam_id), "station": str(station), "text": str(text)})
        return out


class SourcePoller:
    """One poll cycle fetches every configured source and publishes what is new; a source that fails or whose
    circuit is open is reported as unavailable and skipped until the next cycle."""

    def __init__(
        self,
        bus: Bus,
        stations: Iterable[str],
        weather: WeatherSource | None = None,
        notams: NotamSource | None = None,
        metrics: Metrics | None = None,
        remember: int = 5000,
    ) -> None:
        self.bus = bus
        self.stations = [s.strip().upper() for s in stations if s.strip()]
        self.weather = weather
        self.notams = notams
        self.metrics = metrics or Metrics("ingest-service")
        self._seen: deque[str] = deque(maxlen=remember)
        self._seen_set: set[str] = set()
        self.last: dict[str, Any] = {}

    @property
    def breakers(self) -> list[CircuitBreaker]:
        return breakers_of(self.weather, self.notams)

    def _remember(self, key: str) -> None:
        if len(self._seen) == self._seen.maxlen:
            self._seen_set.discard(self._seen[0])
        self._seen.append(key)
        self._seen_set.add(key)

    def _run(self, kind: str, source: Any, topic: str, key_of: Callable[[dict[str, Any]], str]) -> dict[str, Any]:
        if source is None:
            return {"status": "off", "published": 0}
        try:
            items = source.fetch(self.stations)
        except (ResilienceError, SourceError) as exc:
            self.metrics.count(topic, "source_unavailable")
            log.warning("%s source unavailable: %s", kind, exc)
            return {"status": "unavailable", "published": 0, "error": str(exc)}
        published = 0
        for item in items:
            key = key_of(item)
            if key in self._seen_set:
                continue
            try:
                self.bus.publish(topic, item.get("station", key), {"event_id": key, **item})
            except DeliveryError as exc:  # not remembered, so the next cycle sends it again
                self.metrics.count(topic, "undelivered")
                log.warning("%s: %s", kind, exc)
                return {"status": "undelivered", "published": published, "error": str(exc)}
            self._remember(key)
            published += 1
        self.metrics.count(topic, "polled")
        return {"status": "ok", "published": published, "fetched": len(items)}

    def poll_once(self) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()

        def wx_key(item: dict[str, Any]) -> str:
            return f"{item['station']}:{item['observed_at']}"

        def notam_key(item: dict[str, Any]) -> str:
            return f"notam:{item['notam_id']}"

        self.last = {
            "polled_at": now,
            "weather": self._run("weather", self.weather, WX_TOPIC, wx_key),
            "notams": self._run("notam", self.notams, NOTAM_TOPIC, notam_key),
        }
        return self.last

    def run(self, stop: threading.Event, every_s: float) -> None:
        """Poll now, then every `every_s` seconds until `stop` is set."""
        while True:
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 - a bad cycle must not end the poller
                log.exception("poll cycle failed: %s", exc)
            if stop.wait(every_s):
                return
