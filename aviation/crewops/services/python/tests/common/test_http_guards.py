# Author: Animesh Kumar Dubey
"""Caller rate limit with IETF RateLimit headers, and prioritised load shedding."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from crewops.common.http_guards import (
    LoadShedder,
    LoadSheddingMiddleware,
    Priority,
    PriorityRules,
    RateLimitMiddleware,
    exempt,
    limiter_from_env,
    shedder_from_env,
)
from crewops.common.resilience import RateLimiter
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_rate_limiter_headers_follow_the_draft_format():
    clock = Clock()
    limiter = RateLimiter("api", rate=2.0, burst=4, clock=clock)
    assert limiter.headers() == {"RateLimit-Policy": '"default";q=4;w=2', "RateLimit": '"default";r=4;t=0'}
    assert all(limiter.try_acquire() for _ in range(4))
    assert limiter.headers("callers") == {"RateLimit-Policy": '"callers";q=4;w=2', "RateLimit": '"callers";r=0;t=2'}
    assert not limiter.try_acquire() and limiter.rejected == 1
    assert limiter.status() == (0, 0.5, 2.0) and limiter.retry_after() == 1
    clock.now = 0.75
    assert limiter.status()[0] == 1 and limiter.try_acquire()


def test_rate_limit_middleware_answers_429_with_headers_and_never_limits_probes():
    metrics = Metrics("svc")
    limiter = RateLimiter("svc-callers", rate=0.001, burst=2, metrics=metrics)
    app = base_app("svc", metrics, rate_limiter=limiter)

    @app.get("/thing")
    def thing() -> dict:
        return {"ok": True}

    client = TestClient(app)
    first = client.get("/thing")
    assert first.status_code == 200 and first.headers["ratelimit"] == '"default";r=1;t=1000'
    assert first.headers["ratelimit-policy"] == '"default";q=2;w=2000'
    assert client.get("/thing").status_code == 200
    refused = client.get("/thing")
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) >= 1
    assert refused.headers["ratelimit"].startswith('"default";r=0') and refused.json()["detail"]
    assert refused.headers["x-correlation-id"], "the correlation middleware wraps the limiter"
    for _ in range(5):
        assert client.get("/health/live").status_code == 200
    assert "ratelimit" not in client.get("/metrics").headers
    load = client.get("/health/load").json()
    assert load["rate_limit"]["rejected"] == 1 and load["shedding"] is None


def test_limiter_and_shedder_from_env():
    assert limiter_from_env("svc", env={}) is None
    assert limiter_from_env("svc", env={"RATE_LIMIT_RPS": "0"}) is None
    limiter = limiter_from_env("svc", env={"RATE_LIMIT_RPS": "5"})
    assert limiter.rate == 5 and limiter.burst == 10
    assert limiter_from_env("svc", env={"RATE_LIMIT_RPS": "0.2", "RATE_LIMIT_BURST": "3"}).burst == 3
    assert limiter_from_env("svc", env={"RATE_LIMIT_RPS": "0.2"}).burst == 1
    assert shedder_from_env("svc", 0, env={}) is None
    assert shedder_from_env("svc", 8, env={"SHED_MAX_CONCURRENCY": "0"}) is None
    shed = shedder_from_env("svc", 8, env={"SHED_LOW_SHARE": "0.25", "SHED_RETRY_AFTER_S": "3"})
    assert shed.max_concurrent == 8 and shed.low_limit == 2 and shed.retry_after_s == 3
    assert shedder_from_env("svc", 8, env={"SHED_MAX_CONCURRENCY": "40"}).max_concurrent == 40


def test_rate_limit_env_turns_it_on_for_every_base_app(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_RPS", "1")
    app = base_app("svc", Metrics("svc"))
    assert app.state.rate_limiter is not None and app.state.rate_limiter.burst == 2


def test_priority_rules():
    rules = PriorityRules(critical=[("POST", r"^/solve$")], low=[("GET", r"^/"), ("*", r"^/debug")])
    assert rules.classify("post", "/solve") is Priority.CRITICAL
    assert rules.classify("GET", "/board/latest") is Priority.LOW
    assert rules.classify("DELETE", "/debug/x") is Priority.LOW
    assert rules.classify("POST", "/runs") is Priority.NORMAL
    assert PriorityRules().classify("GET", "/x") is Priority.NORMAL
    assert exempt("/health/ready") and exempt("/metrics") and not exempt("/healthy")


def test_shedder_sheds_low_first_then_normal_never_critical():
    metrics = Metrics("svc")
    shed = LoadShedder("svc", max_concurrent=4, low_share=0.5, metrics=metrics)
    assert shed.admit(Priority.LOW) and shed.admit(Priority.NORMAL)  # 2 in flight
    assert not shed.admit(Priority.LOW), "LOW stops at half the limit"
    assert shed.admit(Priority.NORMAL) and shed.admit(Priority.NORMAL)  # 4 in flight
    assert not shed.admit(Priority.NORMAL)
    assert shed.admit(Priority.CRITICAL) and shed.in_flight == 5
    assert shed.snapshot()["shed"] == {"CRITICAL": 0, "NORMAL": 1, "LOW": 1}
    for _ in range(10):
        shed.release()
    assert shed.in_flight == 0
    with pytest.raises(ValueError):
        LoadShedder("x", 0)
    with pytest.raises(ValueError):
        LoadShedder("x", 2, low_share=0)
    assert LoadShedder("x", 1, low_share=0.1).low_limit == 1


def test_shedding_middleware_under_real_concurrency():
    """Hold requests open on an event, then see which new ones get in."""
    from fastapi import FastAPI

    app = FastAPI()
    gate = asyncio.Event()
    entered = asyncio.Event()
    count = {"in": 0}

    @app.get("/slow")
    async def slow() -> dict:
        count["in"] += 1
        if count["in"] >= 2:
            entered.set()
        await gate.wait()
        return {"ok": True}

    @app.post("/solve")
    async def solve() -> dict:
        return {"solved": True}

    @app.get("/health/live")
    async def live() -> dict:
        return {"status": "UP"}

    shedder = LoadShedder("svc", max_concurrent=2, low_share=1.0, retry_after_s=2)
    rules = PriorityRules(critical=[("POST", r"^/solve$")], low=[("GET", r"^/")])
    guarded = LoadSheddingMiddleware(app, shedder, rules)

    async def scenario():
        transport = httpx.ASGITransport(app=guarded)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            held = [asyncio.create_task(client.get("/slow")) for _ in range(2)]
            await asyncio.wait_for(entered.wait(), 5)
            shed = await client.get("/slow")
            critical = await client.post("/solve")
            probe = await client.get("/health/live")
            gate.set()
            done = await asyncio.gather(*held)
            return shed, critical, probe, done

    shed, critical, probe, done = asyncio.run(scenario())
    assert shed.status_code == 503 and shed.headers["retry-after"] == "2" and shed.json()["priority"] == "LOW"
    assert critical.status_code == 200 and probe.status_code == 200
    assert all(r.status_code == 200 for r in done) and shedder.in_flight == 0


def test_middlewares_pass_non_http_scopes_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    limiter = RateLimiter("x", rate=1, burst=1)
    asyncio.run(RateLimitMiddleware(inner, limiter)({"type": "lifespan"}, None, None))
    asyncio.run(LoadSheddingMiddleware(inner, LoadShedder("x", 1), PriorityRules())({"type": "lifespan"}, None, None))
    assert seen == ["lifespan", "lifespan"]
