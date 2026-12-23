# Author: Animesh Kumar Dubey
"""risk-engine's consumers: forecasts debounced into one run, actual delays pinned, the forecast kept for the
solver, and the Kafka wiring and readiness."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus, envelope
from crewops.risk import publisher as pub
from crewops.risk import service as rs


def _consumer(engine, fake_redis, **kw):
    bus = MemoryBus()
    publisher = pub.RiskPublisher(bus, fake_redis, seed=1)
    return rs.RiskConsumer(rs.RiskService(engine, publisher), **kw), bus


def test_a_burst_of_forecasts_makes_one_run_on_the_newest(engine, forecast, fake_redis):
    consumer, bus = _consumer(engine, fake_redis, quiet_s=60, max_wait_s=120)
    for n in range(3):
        consumer.handle("delay.forecast.v1", envelope({**forecast, "run_id": f"burst-{n}"}))
    assert consumer.debouncer.flush() == [] and consumer.debouncer.pending == 1  # still in the quiet window
    out = consumer.debouncer.flush(force=True)
    assert [r["run_id"] for r in out] == ["burst-2"] and len(bus.messages["risk.items.v1"]) == 1
    assert pub.read_latest(fake_redis)["run_id"] == "burst-2"
    stored = rs.read_forecast(fake_redis, "burst-2")
    assert stored["run_id"] == "burst-2" and stored["forecasts"]
    assert rs.read_forecast(fake_redis, "never") is None
    assert consumer.status()["last_run"]["run_id"] == "burst-2"


def test_actual_delays_are_pinned_into_the_forecast(engine, forecast, fake_redis):
    consumer, _ = _consumer(engine, fake_redis)
    leg = forecast["forecasts"][0]["leg_id"]
    assert consumer.merged(forecast) is forecast  # nothing known yet
    status = {
        "leg_id": leg,
        "status": "DEPARTED",
        "sched_dep": "2026-06-02T12:00:00+00:00",
        "act_dep": "2026-06-02T12:47:00+00:00",
    }
    consumer.handle("flight.status.v1", status)
    consumer.handle("flight.status.v1", {"leg_id": leg, "status": "SCHEDULED", "sched_dep": "x", "act_dep": None})
    consumer.handle("flight.status.v1", {"status": "DEPARTED"})  # no leg id: ignored
    merged = consumer.merged(forecast)
    rows = [f for f in merged["forecasts"] if f["leg_id"] == leg]
    assert sorted(r["horizon_min"] for r in rows) == [120, 240, 360]
    assert all(r["p10"] == r["p50"] == r["p90"] == 47.0 for r in rows)
    consumer.handle("flight.status.v1", {"leg_id": leg, "status": "CANCELLED"})
    assert consumer.status()["actual_delays"] == 0


def test_actual_delays_are_bounded(engine, fake_redis):
    consumer, _ = _consumer(engine, fake_redis, max_actuals=2)
    for n in range(3):
        consumer.observe(
            {
                "leg_id": f"L{n}",
                "status": "DEPARTED",
                "sched_dep": "2026-06-02T12:00:00Z",
                "act_dep": "2026-06-02T12:10:00Z",
            }
        )
    assert list(consumer.actual) == ["L1", "L2"]


def test_bad_forecasts_and_unknown_topics_raise(engine, fake_redis):
    consumer, _ = _consumer(engine, fake_redis)
    with pytest.raises(Exception, match="required"):
        consumer.handle("delay.forecast.v1", {"run_id": "x"})
    with pytest.raises(ValueError, match="does not consume"):
        consumer.handle("risk.items.v1", {})
    # A forecast that names no known leg fails in the debounced run: counted, not raised.
    consumer.handle(
        "delay.forecast.v1",
        {
            "event_id": "e",
            "occurred_at": "2026-06-02T00:00:00Z",
            "run_id": "r",
            "model_version": "m",
            "forecasts": [{"leg_id": "nope", "horizon_min": 120, "p10": 0, "p50": 1, "p90": 2}],
        },
    )
    assert consumer.debouncer.flush(force=True) == [] and consumer.debouncer.failures == 1


def test_consumers_start_with_the_app_and_drive_readiness(engine, forecast, fake_redis):
    consumer, bus = _consumer(engine, fake_redis, quiet_s=0.05, max_wait_s=1)
    seen = []

    def consume(bootstrap, group, topics, handle, stop, **options):
        seen.append((group, topics, options))
        if topics == ["delay.forecast.v1"]:
            handle("delay.forecast.v1", envelope({**forecast, "run_id": "via-kafka"}))
        while not stop():
            time.sleep(0.01)

    assert rs.build_consumers(consumer, {}) == []
    runners = rs.build_consumers(consumer, {"KAFKA_BOOTSTRAP": "k:9092"}, consume=consume)
    app = rs.create_app(engine, consumer.service.publisher, consumer=consumer, consumers=runners)
    with TestClient(app) as client:
        deadline = time.monotonic() + 30
        while not bus.messages["risk.items.v1"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert client.get("/health/ready").status_code == 200
        state = client.get("/consumer").json()
        assert state["last_run"]["run_id"] == "via-kafka" and len(state["consumers"]) == 2
    groups = {tuple(t): (g, o) for g, t, o in seen}
    assert groups[("delay.forecast.v1",)] == ("risk-engine", {})
    status_group, options = groups[("flight.status.v1", "roster.changed.v1")]
    assert status_group.startswith("risk-engine-") and options == {"commit": False}
    assert TestClient(rs.create_app(engine, consumer.service.publisher)).get("/consumer").status_code == 404


def test_default_factory_with_kafka(monkeypatch, fake_redis):
    real = rs.build_parts
    monkeypatch.setattr(rs, "build_parts", lambda: real(fake_redis))
    monkeypatch.setenv("PATHS", "50")

    def idle(bootstrap, group, topics, handle, stop, **options):
        while not stop():
            time.sleep(0.01)

    app = rs.build_default({"KAFKA_BOOTSTRAP": "k:9092", "RISK_DEBOUNCE_S": "1"}, consume=idle)
    assert app.state.consumer.debouncer.quiet_s == 1 and len(app.state.consumers) == 2
    assert rs.build_default({}).state.consumer is None


def test_roster_changes_reach_the_engines_world(engine, fake_redis, risk_world):
    import copy

    from crewops.risk.engine import RiskEngine

    world = copy.deepcopy(risk_world[1])
    consumer, _ = _consumer(RiskEngine(world, paths=50), fake_redis)
    ref = world.duties_on(world.start)[0]
    reserve = world.reserves(base=world.crews[ref.crew_id].base, rank=world.crews[ref.crew_id].rank)[0]
    consumer.handle(
        "roster.changed.v1",
        envelope(
            {
                "option_id": "opt-risk",
                "roster_version": 5,
                "crew_ids": [ref.crew_id, reserve],
                "changes": [
                    {"type": "RESERVE", "crew_id": ref.crew_id, "pairing_id": ref.pairing_id, "other_crew_id": reserve}
                ],
            }
        ),
    )
    assert consumer.status()["roster"] == {"roster_version": 5, "options_applied": 1}
    assert world.crew_on(ref.pairing_id)[world.crews[reserve].rank] == reserve
