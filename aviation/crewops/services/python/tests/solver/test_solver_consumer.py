# Author: Animesh Kumar Dubey
"""recovery-solver's consumer: requests from the bus, the forecast the risk run scored, the lock retried, and the
Kafka wiring and readiness."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from crewops.common import contracts
from crewops.common.bus import MemoryBus, envelope
from crewops.solver import service as ss
from crewops.solver.worker import ClusterLocked, InMemoryProvider, SolveWorker, lock_key


def _request(sc, scenario_id="sc-bus", run_id="risk-run-1"):
    return envelope(
        {
            "scenario_id": scenario_id,
            "cluster_id": "CL-bus",
            "crew_ids": sc.at_risk,
            "risk_ids": [f"{run_id}:{c}:DUTY_BREACH" for c in sc.at_risk],
            "deadline_s": 30,
            "roster_version": 3,
        }
    )


class Broken:
    def get(self, name):
        raise ConnectionError("redis down")


def test_run_of_reads_the_risk_run_from_risk_ids():
    assert ss.run_of(["snap-1:C1:DUTY_BREACH", "snap-1:C2:MISSED_CONNECTION"]) == "snap-1"
    assert ss.run_of(["a:C1:DUTY_BREACH", "b:C1:DUTY_BREACH"]) == "b"
    assert ss.run_of(["no-run"]) is None and ss.run_of([]) is None


def test_stored_forecast_provider(scenario, fake_redis):
    fallback = InMemoryProvider(scenario.engine, {"forecasts": []}, scenario.sim.service_date, "fallback")
    fake_redis.set("risk:forecast:risk-run-1", json.dumps(scenario.forecast))
    provider = ss.StoredForecastProvider(scenario.engine, fake_redis, fallback)
    ctx = provider.context(_request(scenario))
    assert ctx.run_id == "risk-run-1" and ctx.day == scenario.sim.service_date
    assert ctx.forecast["forecasts"] == scenario.forecast["forecasts"]
    assert provider.context(_request(scenario, run_id="other")).run_id == "fallback"
    assert (
        ss.StoredForecastProvider(scenario.engine, Broken(), fallback).context(_request(scenario)).run_id == "fallback"
    )
    with pytest.raises(LookupError, match="no stored forecast"):
        ss.StoredForecastProvider(scenario.engine, None).context(_request(scenario))


def test_consumer_publishes_options_skips_repeats_and_retries_a_locked_cluster(scenario, fake_redis):
    fake_redis.set("risk:forecast:risk-run-1", json.dumps(scenario.forecast))
    bus = MemoryBus()
    worker = SolveWorker(
        InMemoryProvider(scenario.engine, {"forecasts": []}, scenario.sim.service_date), bus, fake_redis, paths=300
    )
    worker.provider = ss.StoredForecastProvider(scenario.engine, worker.redis)
    consumer = ss.SolveConsumer(worker)
    request = _request(scenario)
    out = consumer.handle("recovery.requested.v1", request)
    contracts.validate("recovery.options.v1", out)
    assert out["status"] in ("OPTIMAL", "FEASIBLE") and out["options"]
    assert consumer.last == {"scenario_id": "sc-bus", "status": out["status"], "options": len(out["options"])}
    assert consumer.handle("recovery.requested.v1", request) is None  # the same event again
    fake_redis.set(lock_key("CL-bus"), "another-solver")
    with pytest.raises(ClusterLocked):
        consumer.handle("recovery.requested.v1", _request(scenario, "sc-next"))
    with pytest.raises(Exception, match="required"):
        consumer.handle("recovery.requested.v1", {"scenario_id": "x"})


def test_default_factory_wires_the_consumer(fake_redis, monkeypatch):
    monkeypatch.setenv("PATHS", "100")
    seen = []

    def consume(bootstrap, group, topics, handle, stop, **options):
        seen.append((group, topics, options))
        while not stop():
            time.sleep(0.01)

    app = ss.build_default(fake_redis, {"KAFKA_BOOTSTRAP": "k:9092"}, consume)
    assert isinstance(app.state.worker.provider, ss.StoredForecastProvider)
    with TestClient(app) as client:
        deadline = time.monotonic() + 10
        while len(seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert client.get("/health/ready").status_code == 200
        state = client.get("/consumer").json()
        assert state["last"] is None and state["consumers"][0]["group"] == "recovery-solver"
        assert state["roster"] == {"roster_version": None, "options_applied": 0}
    by_topic = {tuple(t): (g, o) for g, t, o in seen}
    group, options = by_topic[("recovery.requested.v1",)]
    assert group == "recovery-solver" and ClusterLocked in options["retry_on"]
    roster_group, roster_options = by_topic[("roster.changed.v1",)]
    assert roster_group.startswith("recovery-solver-") and roster_options == {"commit": False}
    plain = ss.build_default(fake_redis, {})
    assert TestClient(plain).get("/consumer").status_code == 404
