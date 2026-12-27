# Author: Animesh Kumar Dubey
"""Failure tests: cut or slow the link to Redis, MongoDB and the LLM with Toxiproxy, check that each service
degrades the way its design says, and that it recovers once the link is back."""

from __future__ import annotations

import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notam"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "briefing"))
from briefing_samples import NOTAMS, NOW, OPTIONS, RISK, WEATHER  # noqa: E402
from notam_fakes import RWY, FakeDatabase  # noqa: E402

from crewops.briefing.facts import FactSheet  # noqa: E402
from crewops.briefing.service import BriefingService  # noqa: E402
from crewops.briefing.store import BriefingStore  # noqa: E402
from crewops.briefing.writer import BriefingWriter  # noqa: E402
from crewops.common.bus import MemoryBus  # noqa: E402
from crewops.common.config import Settings  # noqa: E402
from crewops.common.resilience import BreakerState, CircuitBreaker, GuardedClient  # noqa: E402
from crewops.notam import standin  # noqa: E402
from crewops.notam.app import create_app as notam_app  # noqa: E402
from crewops.notam.cache import NotamCache  # noqa: E402
from crewops.notam.llm import LlmClient, StandInLlm, TransientLlmError  # noqa: E402
from crewops.notam.schema import ParsedNotam  # noqa: E402
from crewops.notam.service import NotamService  # noqa: E402
from crewops.notam.store import NotamRepository, ReviewQueue, guard_stores  # noqa: E402
from crewops.risk.publisher import RiskPublisher, read_latest  # noqa: E402
from crewops.risk.service import create_app as risk_app  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.failure]
RESET_S = 1.0


def wait_until(check, timeout: float = 10.0, step: float = 0.1) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(step)
    return False


def timed(fn, *args, **kwargs) -> tuple[Any, float]:
    started = time.perf_counter()
    out = fn(*args, **kwargs)
    return out, time.perf_counter() - started


# Redis ------------------------------------------------------------------------------------------------------
def redis_client(toxiproxy):
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    host, port = toxiproxy.address("redis")
    # what production sets (socket timeouts), with the client's own retries off so the breaker is what is tested
    return redis.Redis(
        host=host, port=port, socket_timeout=0.5, socket_connect_timeout=0.5, retry=Retry(NoBackoff(), 0)
    )


def guarded(client, name: str) -> GuardedClient:
    return GuardedClient(client, CircuitBreaker(name, failure_threshold=3, reset_timeout=RESET_S))


@dataclass
class TinyRun:
    """The fields RiskPublisher reads from a RiskRun."""

    run_id: str
    threshold: float = 0.3
    elapsed_s: float = 0.1
    items: list[dict[str, Any]] = field(default_factory=list)
    run_time_s: float | None = None

    def board(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "generated_at": NOW.isoformat(),
            "threshold": self.threshold,
            "items": self.items,
        }


def test_redis_cut_off_cache_misses_fast_board_goes_stale_and_both_recover(toxiproxy):
    parsed = ParsedNotam.model_validate(standin.parse(RWY))
    cache_redis = guarded(redis_client(toxiproxy), "redis-notam-cache")
    cache = NotamCache(cache_redis, "notam-v1", "stand-in-rules")
    cache.put(RWY, parsed, "KJFK")
    assert cache.get(RWY) is not None and cache.hits == 1

    publisher = RiskPublisher(MemoryBus(), guarded(redis_client(toxiproxy), "redis-risk-board"))
    assert publisher.publish(TinyRun(f"before-{uuid.uuid4().hex[:6]}")) is not None and publisher.stale is False
    board_api = TestClient(risk_app(None, publisher))
    assert board_api.get("/board/latest").json()["stale"] is False

    # black-hole the link: bytes are held, so every call waits for its socket timeout ...
    toxiproxy.add_toxic("redis", "blackhole", "timeout", {"timeout": 0})
    slow = [timed(cache.get, RWY)[1] for _ in range(3)]
    assert all(0.3 < s < 2.0 for s in slow), slow
    assert cache_redis.breaker.state is BreakerState.OPEN
    # ... until the breaker opens: then a lookup is a miss at once
    value, seconds = timed(cache.get, RWY)
    assert value is None and seconds < 0.05 and cache.errors == 4

    event = publisher.publish(TinyRun("during-outage"))
    assert event is not None, "the bus event still goes out"
    assert publisher.stale is True
    for _ in range(3):
        publisher.publish(TinyRun("during-outage"))
    assert publisher.redis.breaker.state is BreakerState.OPEN
    down = board_api.get("/board/latest")
    assert down.status_code == 503 and "unavailable" in down.json()["detail"]

    # restore the link: after reset_timeout one trial call closes each breaker
    toxiproxy.remove_toxic("redis", "blackhole")
    assert wait_until(lambda: cache.get(RWY) is not None, timeout=5 + RESET_S)
    assert cache_redis.breaker.state is BreakerState.CLOSED
    assert wait_until(
        lambda: publisher.publish(TinyRun("after")) is not None and not publisher.stale, timeout=5 + RESET_S
    )
    assert read_latest(publisher.redis)["run_id"] == "after"
    assert board_api.get("/board/latest").json()["stale"] is False


def test_redis_proxy_disabled_is_refused_quickly_and_recovers(toxiproxy):
    client = guarded(redis_client(toxiproxy), "redis-notam-cache")
    cache = NotamCache(client, "notam-v1", "stand-in-rules")
    assert cache.get("A0001/26 NOTAMN") is None and cache.misses == 1
    toxiproxy.set_enabled("redis", False)
    times = [timed(cache.get, "A0001/26 NOTAMN")[1] for _ in range(4)]
    assert client.breaker.state is BreakerState.OPEN and max(times) < 1.0 and times[-1] < 0.05
    toxiproxy.set_enabled("redis", True)

    def recovered() -> bool:
        cache.get("A0001/26 NOTAMN")
        return client.breaker.state is BreakerState.CLOSED

    assert wait_until(recovered, timeout=5 + RESET_S)


# MongoDB ----------------------------------------------------------------------------------------------------
def test_mongo_cut_off_notam_api_answers_503_fast_then_recovers(toxiproxy):
    """Decision: MongoDB is the system of record (and the review queue), so notam-service does not parse into
    memory while it is down. The API answers 503 with Retry-After at once (breaker open); a bus delivery is
    retried, and the parse it already did is in the Redis cache, so the retry does not call the model again."""
    from pymongo import MongoClient

    host, port = toxiproxy.address("mongo")
    client: MongoClient = MongoClient(
        f"mongodb://{host}:{port}/?directConnection=true",
        tz_aware=True,
        serverSelectionTimeoutMS=800,
        connectTimeoutMS=800,
        socketTimeoutMS=1500,
    )
    db = client[f"failure_{uuid.uuid4().hex[:8]}"]
    repo, review = guard_stores(NotamRepository(db), ReviewQueue(db), failure_threshold=2, reset_timeout=RESET_S)
    settings = Settings(prompt_version="notam-v1", confidence_min=0.8)
    service = NotamService(StandInLlm(), repo, review, bus=MemoryBus(), settings=settings)
    api = TestClient(notam_app(service), raise_server_exceptions=False)
    body = {"notam_id": "A1234/26", "station": "KJFK", "text": RWY}
    assert api.post("/notams/parse", json=body).json()["status"] == "ACCEPTED"

    toxiproxy.set_enabled("mongo", False)
    first = [timed(api.post, "/notams/parse", json=body) for _ in range(2)]
    assert all(r.status_code == 503 and r.headers["retry-after"] for r, _ in first)
    assert all(s < 3.0 for _, s in first)  # bounded by serverSelectionTimeoutMS, not pymongo's 30 s default
    (fast, seconds) = timed(api.post, "/notams/parse", json=body)
    assert fast.status_code == 503 and seconds < 0.1 and "circuit mongo-notam is open" in fast.json()["detail"]
    assert api.get("/notams/A1234/26").status_code == 503
    assert api.get("/health/breakers").json()["status"] == "DEGRADED"
    assert api.get("/health/live").status_code == 200

    toxiproxy.set_enabled("mongo", True)
    assert wait_until(lambda: api.post("/notams/parse", json=body).status_code == 200, timeout=10 + RESET_S)
    assert api.get("/notams/A1234/26").json()["status"] == "ACCEPTED"
    assert api.get("/health/breakers").json()["status"] == "UP"
    client.drop_database(db.name)
    client.close()


# LLM --------------------------------------------------------------------------------------------------------
def llm_client(toxiproxy, timeout: float = 0.5) -> LlmClient:
    host, port = toxiproxy.address("llm")
    breaker = CircuitBreaker("llm", failure_threshold=2, reset_timeout=RESET_S, failure_on=(TransientLlmError,))
    return LlmClient(f"http://{host}:{port}/v1", "qwen-test", timeout=timeout, retries=0, breaker=breaker)


def services(backend: LlmClient) -> tuple[NotamService, BriefingService, FactSheet]:
    settings = Settings(prompt_version="notam-v1", confidence_min=0.8)
    db = FakeDatabase()
    notams = NotamService(backend, NotamRepository(db), ReviewQueue(db), bus=MemoryBus(), settings=settings)
    briefings = BriefingService(BriefingWriter(backend), BriefingStore(db), bus=MemoryBus())
    return notams, briefings, FactSheet.build("S-20261223-AM", RISK, [OPTIONS], NOTAMS, WEATHER, now=NOW)


@pytest.mark.parametrize("fault", ["latency", "cut"])
def test_llm_slow_or_cut_opens_breaker_review_and_template_then_recovers(toxiproxy, rig, fault):
    backend = llm_client(toxiproxy)
    notams, briefings, facts = services(backend)
    assert notams.parse("A1234/26", "KJFK", RWY).status == "ACCEPTED"
    assert briefings.create(facts)["template_fallback"] is False
    assert backend.telemetry.last.attributes["gen_ai.usage.output_tokens"] == 60

    if fault == "latency":
        toxiproxy.add_toxic("llm", "slow", "latency", {"latency": 3000, "jitter": 0})
    else:
        toxiproxy.set_enabled("llm", False)
    outcomes = [notams.parse(f"A12{i}/26", "KJFK", RWY.replace("A1234/26", f"A12{i}/26")) for i in range(2)]
    assert all(o.status == "REVIEW" and o.issues[0].startswith("llm:") for o in outcomes)
    assert backend.breaker.state is BreakerState.OPEN
    held, seconds = timed(notams.parse, "A1299/26", "KJFK", RWY.replace("A1234/26", "A1299/26"))
    assert held.status == "REVIEW" and "circuit llm is open" in held.issues[0] and seconds < 0.1
    assert backend.telemetry.last.attributes["error.type"] == "circuit_open"
    (saved, seconds) = timed(briefings.create, facts)
    assert saved["template_fallback"] is True and seconds < 0.1
    assert notams.review.get("A1299/26")["status"] == "OPEN"  # queued for a person, never dropped

    if fault == "latency":
        toxiproxy.remove_toxic("llm", "slow")
    else:
        toxiproxy.set_enabled("llm", True)
    time.sleep(RESET_S + 0.1)
    assert notams.parse("A1300/26", "KJFK", RWY.replace("A1234/26", "A1300/26")).status == "ACCEPTED"
    assert backend.breaker.state is BreakerState.CLOSED
    assert briefings.create(facts)["template_fallback"] is False
    assert rig.llm_requests, "the stand-in server answered through Toxiproxy"
    backend.close()
