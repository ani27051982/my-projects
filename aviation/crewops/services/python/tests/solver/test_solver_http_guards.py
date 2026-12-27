# Author: Animesh Kumar Dubey
"""recovery-solver HTTP: Idempotency-Key on POST /solve, and load shedding that never sheds a solve request."""

from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus
from crewops.common.http_guards import LoadShedder
from crewops.solver.service import SHED_RULES, create_app
from crewops.solver.worker import InMemoryProvider, SolveWorker


def _worker(scenario, redis=None):
    provider = InMemoryProvider(scenario.engine, scenario.forecast, scenario.sim.service_date, "guards")
    return SolveWorker(provider, MemoryBus(), redis, paths=200)


def _body(scenario, scenario_id, roster_version=1):
    return {
        "scenario_id": scenario_id,
        "cluster_id": "CL-guard",
        "crew_ids": scenario.at_risk,
        "deadline_s": 20,
        "roster_version": roster_version,
    }


def test_idempotency_key_replays_the_first_answer(scenario, fake_redis):
    worker = _worker(scenario, fake_redis)
    client = TestClient(create_app(worker))
    headers = {"Idempotency-Key": '"solve-guard-1"'}
    first = client.post("/solve", json=_body(scenario, "sc-guard-1"), headers=headers)
    assert first.status_code == 200 and first.json()["status"] in ("OPTIMAL", "FEASIBLE")
    again = client.post("/solve", json=_body(scenario, "sc-guard-1"), headers=headers)
    assert again.json() == first.json() and again.headers["idempotent-replayed"] == "true"
    event = {**_body(scenario, "sc-guard-1"), "event_id": first.json()["event_id"]}
    assert client.post("/solve", json=event).json()["options"]
    without_key = client.post("/solve", json=event)
    assert without_key.json()["skipped"] is True  # the worker's own duplicate check (by event id) still applies
    reused = client.post("/solve", json=_body(scenario, "sc-guard-2"), headers=headers)
    assert reused.status_code == 422
    assert any(k.startswith("idem:http:recovery-solver:") for k in fake_redis.data)
    bad = client.post("/solve", json={"scenario_id": "x"}, headers={"Idempotency-Key": "k-bad"})
    assert bad.status_code == 422
    retried = client.post("/solve", json={"scenario_id": "x"}, headers={"Idempotency-Key": "k-bad"})
    assert retried.status_code == 422, "an error is not stored, so the same key runs again"


def test_overload_sheds_reads_but_never_a_solve(scenario):
    shedder = LoadShedder("recovery-solver", max_concurrent=2, retry_after_s=3)
    client = TestClient(create_app(_worker(scenario), shedder=shedder))
    shedder.in_flight = 2  # two solves already running
    read = client.get("/openapi.json")
    assert read.status_code == 429 and read.headers["retry-after"] == "3" and read.json()["priority"] == "LOW"
    solve = client.post("/solve", json=_body(scenario, "sc-guard-shed"))
    assert solve.status_code == 200 and solve.json()["status"] in ("OPTIMAL", "FEASIBLE")
    assert client.get("/health/ready").status_code == 200 and client.get("/metrics").status_code == 200
    assert client.get("/health/load").json()["shedding"]["shed"]["LOW"] == 1
    assert shedder.in_flight == 2
    assert SHED_RULES.classify("POST", "/solve").name == "CRITICAL"


def test_default_shedder_comes_from_the_environment(scenario, monkeypatch):
    monkeypatch.setenv("SHED_MAX_CONCURRENCY", "5")
    app = create_app(_worker(scenario))
    assert app.state.shedder.max_concurrent == 5
    monkeypatch.setenv("SHED_MAX_CONCURRENCY", "0")
    assert create_app(_worker(scenario)).state.shedder is None
