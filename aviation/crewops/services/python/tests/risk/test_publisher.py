"""Tests for the risk board publisher and the risk-engine app."""

# Author: Animesh Kumar Dubey
import json
import random

from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus
from crewops.risk import publisher as pub
from crewops.risk.service import create_app


def test_board_then_pointer_with_jittered_ttl(engine, forecast, fake_redis):
    bus = MemoryBus()
    p = pub.RiskPublisher(bus, fake_redis, seed=1)
    run = engine.run(forecast, run_id="r-1")
    event = p.publish(run)
    assert event is not None and bus.messages["risk.items.v1"][0]["run_id"] == "r-1"
    assert list(fake_redis.data) == ["risk:board:r-1", "risk:latest"]
    assert all(7200 <= t <= 7920 for t in fake_redis.ttl.values())
    board = pub.read_latest(fake_redis)
    assert board == json.loads(json.dumps(run.board()))
    assert not p.stale


def test_over_budget_run_publishes_nothing(engine, forecast, fake_redis):
    p = pub.RiskPublisher(MemoryBus(), fake_redis, budget_s=0.0)
    assert p.publish(engine.run(forecast, run_id="slow")) is None
    assert p.stale and pub.read_latest(fake_redis) is None


def test_helpers():
    assert pub.board_key("x") == "risk:board:x"
    r = random.Random(0)
    assert all(100 <= pub.jittered(100, r) <= 110 for _ in range(50))
    assert pub._text(None) is None and pub._text(b"a") == "a"


def test_app_runs_and_serves_the_board(engine, forecast, fake_redis):
    p = pub.RiskPublisher(MemoryBus(), fake_redis)
    client = TestClient(create_app(engine, p))
    assert client.get("/board/latest").status_code == 404
    body = {k: forecast[k] for k in ("run_id", "occurred_at", "model_version", "forecasts")}
    resp = client.post("/runs", json=body)
    assert resp.status_code == 200 and resp.json()["published"] is True
    latest = client.get("/board/latest").json()
    assert latest["run_id"] == forecast["run_id"] and latest["stale"] is False
    assert client.post("/runs", json={"run_id": "x"}).status_code == 422
    assert client.post("/runs", json={"run_id": "x", "occurred_at": body["occurred_at"]}).status_code == 422
    bad = {
        "run_id": "x",
        "occurred_at": body["occurred_at"],
        "model_version": "m",
        "forecasts": [{"leg_id": "nope", "horizon_min": 120, "p10": 0, "p50": 0, "p90": 0}],
    }
    assert client.post("/runs", json=bad).status_code == 422
    assert client.get("/health/ready").json() == {"status": "UP"}
    no_store = TestClient(create_app(engine, pub.RiskPublisher(MemoryBus())))
    assert no_store.get("/board/latest").status_code == 503


def test_the_board_is_there_when_the_risk_items_go_out(engine, forecast, fake_redis):
    bus, run = MemoryBus(), engine.run(forecast)
    seen = []
    bus.subscribe("risk.items.v1", lambda event: seen.append((pub.read_latest(fake_redis) or {}).get("run_id")))
    pub.RiskPublisher(bus, fake_redis).publish(run)
    assert seen == [run.run_id]
