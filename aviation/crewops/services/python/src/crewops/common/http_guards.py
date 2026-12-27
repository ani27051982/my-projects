# Author: Animesh Kumar Dubey
"""Guards in front of a service's HTTP API: a caller rate limit with the IETF RateLimit headers, and
prioritised load shedding under overload. Both are pure ASGI middleware; health probes and /metrics are never
limited, counted or shed, so Kubernetes and Prometheus can always see an overloaded pod.

Load shedding: requests are sorted into CRITICAL (never shed: a recovery solve, a NOTAM confirm or correct),
NORMAL and LOW (cheap reads a client can repeat, such as the risk board). At most `max_concurrent` requests are
in flight; LOW requests are refused once `low_share` of that is used, NORMAL ones at the limit, CRITICAL ones
are always let in (and count towards the limit, so they push the others out first). A refused request gets 429
with Retry-After, as from crew-ops-api: the gateway neither retries it nor counts it against its breaker.

    RATE_LIMIT_RPS=0 (off) RATE_LIMIT_BURST=2*RPS   SHED_MAX_CONCURRENCY  SHED_LOW_SHARE=0.5  SHED_RETRY_AFTER_S=1
"""

from __future__ import annotations

import enum
import json
import os
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from crewops.common.resilience import RateLimiter
from crewops.common.telemetry import Metrics

EXEMPT_PREFIXES = ("/health/", "/metrics")


def exempt(path: str) -> bool:
    return path.startswith(EXEMPT_PREFIXES)


async def send_json(send: Any, status: int, body: dict[str, Any], headers: dict[str, str]) -> None:
    payload = json.dumps(body).encode()
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    raw += [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})


# Rate limit ---------------------------------------------------------------------------------------------------
class RateLimitMiddleware:
    """One token bucket for the service's callers. Every limited response carries RateLimit-Policy and
    RateLimit; a refused one is 429 with Retry-After."""

    def __init__(self, app: Any, limiter: RateLimiter, policy: str = "default") -> None:
        self.app = app
        self.limiter = limiter
        self.policy = policy

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or exempt(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        if not self.limiter.try_acquire():
            headers = {**self.limiter.headers(self.policy), "Retry-After": str(self.limiter.retry_after())}
            await send_json(send, 429, {"detail": "rate limit exceeded"}, headers)
            return
        extra = [(k.lower().encode(), v.encode()) for k, v in self.limiter.headers(self.policy).items()]

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self.app(scope, receive, send_with_headers)


def limiter_from_env(
    service: str, metrics: Metrics | None = None, env: dict[str, str] | None = None
) -> RateLimiter | None:
    """RATE_LIMIT_RPS > 0 turns the caller limit on (burst RATE_LIMIT_BURST, default twice the rate)."""
    env = dict(os.environ) if env is None else env
    rate = float(env.get("RATE_LIMIT_RPS", "0") or 0)
    if rate <= 0:
        return None
    burst = int(env.get("RATE_LIMIT_BURST", "") or max(int(rate * 2), 1))
    return RateLimiter(f"{service}-callers", rate=rate, burst=burst, metrics=metrics)


# Load shedding ------------------------------------------------------------------------------------------------
class Priority(enum.IntEnum):
    CRITICAL = 0
    NORMAL = 1
    LOW = 2


Rule = tuple[str, str]  # (HTTP method or "*", path regex matched from the start)


@dataclass
class PriorityRules:
    critical: list[Rule] = field(default_factory=list)
    low: list[Rule] = field(default_factory=list)
    default: Priority = Priority.NORMAL

    def __post_init__(self) -> None:
        self._critical = [(m.upper(), re.compile(p)) for m, p in self.critical]
        self._low = [(m.upper(), re.compile(p)) for m, p in self.low]

    @staticmethod
    def _hit(rules: Iterable[tuple[str, re.Pattern[str]]], method: str, path: str) -> bool:
        return any((m == "*" or m == method) and p.match(path) for m, p in rules)

    def classify(self, method: str, path: str) -> Priority:
        method = method.upper()
        if self._hit(self._critical, method, path):
            return Priority.CRITICAL
        if self._hit(self._low, method, path):
            return Priority.LOW
        return self.default


class LoadShedder:
    def __init__(
        self,
        name: str,
        max_concurrent: int,
        low_share: float = 0.5,
        retry_after_s: int = 1,
        metrics: Metrics | None = None,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be at least 1")
        if not 0.0 < low_share <= 1.0:
            raise ValueError("low_share must be in (0, 1]")
        self.name = name
        self.max_concurrent = max_concurrent
        self.low_limit = max(int(max_concurrent * low_share), 1)
        self.retry_after_s = retry_after_s
        self.metrics = metrics
        self._lock = threading.Lock()
        self.in_flight = 0
        self.shed: dict[str, int] = {p.name: 0 for p in Priority}

    def admit(self, priority: Priority) -> bool:
        with self._lock:
            limit = {Priority.NORMAL: self.max_concurrent, Priority.LOW: self.low_limit}.get(priority)
            if limit is not None and self.in_flight >= limit:
                self.shed[priority.name] += 1
                if self.metrics is not None:
                    self.metrics.rejected("load_shedder", f"{self.name}:{priority.name.lower()}")
                return False
            self.in_flight += 1
            if self.metrics is not None:
                self.metrics.set("http_in_flight", self.in_flight)
            return True

    def release(self) -> None:
        with self._lock:
            self.in_flight = max(self.in_flight - 1, 0)
            if self.metrics is not None:
                self.metrics.set("http_in_flight", self.in_flight)

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "in_flight": self.in_flight,
            "max_concurrent": self.max_concurrent,
            "low_limit": self.low_limit,
            "shed": dict(self.shed),
        }


class LoadSheddingMiddleware:
    def __init__(self, app: Any, shedder: LoadShedder, rules: PriorityRules) -> None:
        self.app = app
        self.shedder = shedder
        self.rules = rules

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or exempt(path):
            await self.app(scope, receive, send)
            return
        priority = self.rules.classify(scope.get("method", "GET"), path)
        if not self.shedder.admit(priority):
            await send_json(
                send,
                429,
                {"detail": "overloaded: request shed", "priority": priority.name},
                {"Retry-After": str(self.shedder.retry_after_s)},
            )
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.shedder.release()


def shedder_from_env(
    service: str, default_max: int, metrics: Metrics | None = None, env: dict[str, str] | None = None
) -> LoadShedder | None:
    """SHED_MAX_CONCURRENCY (default `default_max`; 0 turns shedding off), SHED_LOW_SHARE, SHED_RETRY_AFTER_S."""
    env = dict(os.environ) if env is None else env
    limit = int(env.get("SHED_MAX_CONCURRENCY", "") or default_max)
    if limit <= 0:
        return None
    return LoadShedder(
        service,
        limit,
        low_share=float(env.get("SHED_LOW_SHARE", "") or 0.5),
        retry_after_s=int(env.get("SHED_RETRY_AFTER_S", "") or 1),
        metrics=metrics,
    )
