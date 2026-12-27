# Author: Animesh Kumar Dubey
"""risk-engine's consumers: forecasts debounced into one run, actual delays pinned, the forecast kept for the
solver, and the Kafka wiring and readiness."""

from __future__ import annotations

import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus, envelope
from crewops.data import network_sim as ns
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


def _departed(row, delay_min):
    dep = row.sched_dep
    return {
        "leg_id": row.leg_id,
        "status": "DEPARTED",
        "sched_dep": dep.isoformat(),
        "act_dep": (dep + pd.Timedelta(minutes=delay_min)).isoformat(),
    }


def test_the_second_day_is_scored_as_the_second_day(engine, risk_world, fake_redis):
    """Once a whole day has departed, its legs must not pull the next day's forecast back to it."""
    net, _ = risk_world
    first, second = ns.simulate_day(net, 0), ns.simulate_day(net, 1)
    consumer, bus = _consumer(engine, fake_redis)
    for row in first.planned.itertuples(index=False):
        consumer.handle("flight.status.v1", _departed(row, 5))
    gone = second.planned.iloc[0]
    consumer.handle("flight.status.v1", _departed(gone, 33))
    as_of = pd.Timestamp("2026-06-02T13:00:00Z")
    ahead = set(
        second.planned.loc[
            (second.planned["sched_dep"] > as_of) & (second.planned["sched_dep"] <= as_of + pd.Timedelta(hours=6)),
            "leg_id",
        ]
    )
    rows = second.forecasts[second.forecasts["leg_id"].isin(ahead)]
    forecast = envelope(ns.forecast_payload(rows, "day-two", as_of=as_of))
    day_two = set(second.planned["leg_id"])
    merged = consumer.merged(forecast)
    assert {f["leg_id"] for f in merged["forecasts"]} == ahead | {gone.leg_id}
    seen = []
    consumer.service.publisher.publish = lambda run: seen.append(run)
    consumer.run("forecast", forecast)
    assert seen[0].day == engine.day_of(forecast) == second.service_date
    assert {leg for c in seen[0].crews for leg in c.leg_ids} <= day_two


def test_a_leg_an_hour_away_is_scored_with_the_two_hour_forecast(engine, storm_day, fake_redis):
    leg = storm_day.planned.sort_values("sched_dep").iloc[60]
    as_of = leg.sched_dep - pd.Timedelta(hours=1)
    rows = [
        {"leg_id": leg.leg_id, "horizon_min": h, "p10": p - 1.0, "p50": p, "p90": p + 1.0}
        for h, p in ((120, 11.0), (240, 22.0), (360, 33.0))
    ]
    forecast = envelope({**ns.forecast_payload(storm_day.forecasts.head(0), "near", as_of=as_of), "forecasts": rows})
    consumer, _ = _consumer(engine, fake_redis)
    seen = []
    consumer.service.publisher.publish = lambda run: seen.append(run)
    consumer.run("forecast", forecast)
    at = engine.table(storm_day.service_date).index[leg.leg_id]
    assert seen[0].quantiles[1][at] == 11.0


def test_the_solver_finds_the_forecast_as_soon_as_the_risk_items_are_out(engine, forecast, fake_redis):
    consumer, bus = _consumer(engine, fake_redis)
    found = []
    bus.subscribe("risk.items.v1", lambda event: found.append(rs.read_forecast(fake_redis, event["run_id"])))
    consumer.run("forecast", envelope({**forecast, "run_id": "in-order"}))
    assert found and found[0]["run_id"] == "in-order" and found[0]["occurred_at"] == forecast["occurred_at"]


def test_a_run_on_request_needs_the_time_of_its_forecast(engine, forecast, fake_redis):
    client = TestClient(rs.create_app(engine, pub.RiskPublisher(MemoryBus(), fake_redis)))
    body = {k: v for k, v in forecast.items() if k != "occurred_at"}
    refused = client.post("/runs", json=body)
    assert refused.status_code == 422 and "occurred_at" in refused.json()["detail"]
    assert client.post("/runs", json=forecast).status_code == 200


def test_forecast_time_reads_naive_times_as_utc():
    from crewops.risk.engine import forecast_time_s

    assert forecast_time_s({"occurred_at": "2026-06-02T12:00:00"}) == forecast_time_s(
        {"occurred_at": "2026-06-02T08:00:00-04:00"}
    )
    with pytest.raises(ValueError, match="no occurred_at"):
        forecast_time_s({"run_id": "r"})
