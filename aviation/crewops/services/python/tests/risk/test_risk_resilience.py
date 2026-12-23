# Author: Animesh Kumar Dubey
"""Redis down: the risk event still goes out, the board is reported stale, and reads answer 503, not 500."""
from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus
from crewops.common.resilience import BreakerState
from crewops.risk import publisher as pub
from crewops.risk.service import build_default, build_parts, create_app


class DownRedis:
    def __init__(self):
        self.down = True
        self.data = {}

    def set(self, name, value, ex=None, nx=False):
        if self.down:
            raise ConnectionError("redis down")
        self.data[name] = value
        return True

    def get(self, name):
        if self.down:
            raise ConnectionError("redis down")
        return self.data.get(name)


def test_redis_down_publishes_event_and_marks_board_stale(engine, forecast):
    bus, redis = MemoryBus(), DownRedis()
    p = pub.RiskPublisher(bus, redis, seed=1)
    run = engine.run(forecast, run_id="r-down")
    assert p.publish(run) is not None and len(bus.messages["risk.items.v1"]) == 1
    assert p.stale
    client = TestClient(create_app(engine, p))
    resp = client.get("/board/latest")
    assert resp.status_code == 503 and "board store unavailable" in resp.json()["detail"]
    for _ in range(3):
        p.publish(run)
    assert p.redis.breaker.state is BreakerState.OPEN
    assert client.get("/health/breakers").json()["breakers"][0]["name"] == "redis-risk-board"
    samples = p.metrics.registry.get_sample_value(
        "crewops_events_total", {"service": "risk-engine", "topic": "risk.items.v1", "outcome": "board_write_failed"})
    assert samples == 4
    redis.down = False
    p.redis.breaker.reset()
    p.publish(run)
    assert not p.stale and pub.read_latest(p.redis)["run_id"] == "r-down"


def test_build_parts_and_default_factory(fake_redis, monkeypatch):
    monkeypatch.setenv("PATHS", "100")
    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    engine, publisher = build_parts(fake_redis)
    assert engine.n_paths == 100 and publisher.redis.client is fake_redis
    app = build_default()
    assert TestClient(app).get("/health/breakers").json()["breakers"][0]["name"] == "redis-risk-board"
