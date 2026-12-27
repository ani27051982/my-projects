"""Tests for the solve worker: contract, lock, idempotency, deadline and the app."""

# Author: Animesh Kumar Dubey
import time

from fastapi.testclient import TestClient
from solver_helpers import independent_check

from crewops.common import contracts
from crewops.common.bus import MemoryBus, envelope
from crewops.solver import timing
from crewops.solver.service import create_app
from crewops.solver.worker import InMemoryProvider, SolveWorker, idem_key, lock_key


def _request(sc, scenario_id="sc-1", deadline=30, crews=None):
    return envelope(
        {
            "scenario_id": scenario_id,
            "cluster_id": "CL-test",
            "crew_ids": crews or sc.at_risk,
            "deadline_s": deadline,
            "roster_version": 7,
        }
    )


def _worker(sc, redis=None, **kw):
    provider = InMemoryProvider(sc.engine, sc.forecast, sc.sim.service_date, "sc-7")
    return SolveWorker(provider, MemoryBus(), redis, paths=300, **kw)


def test_worker_publishes_legal_ranked_options(scenario, fake_redis):
    worker = _worker(scenario, fake_redis)
    request = _request(scenario)
    out = worker.handle(request)
    assert out is not None
    contracts.validate("recovery.options.v1", out)
    assert out["status"] in ("OPTIMAL", "FEASIBLE") and 1 <= len(out["options"]) <= 3
    assert out["solve_seconds"] <= 30
    assert [o["rank"] for o in out["options"]] == list(range(1, len(out["options"]) + 1))
    assert worker.last.crews_in_scope > len(scenario.at_risk) and worker.last.model
    compiled = _compiled(scenario)
    for plan in worker.last_result.plans:
        assert independent_check(scenario, compiled, plan.changes) == []
    assert lock_key("CL-test") not in fake_redis.data
    assert fake_redis.data[idem_key(request["event_id"])] == out["event_id"]
    assert worker.handle(request) is None
    fresh = _worker(scenario, fake_redis)
    assert fresh.handle(request) is None


def _compiled(sc):
    from crewops.solver.compiler import RuleCompiler

    day = sc.sim.service_date
    comp = RuleCompiler(sc.engine, day, sc.engine.deterministic(day, sc.forecast))
    return comp.compile(sc.at_risk)


def test_lock_held_elsewhere_skips_and_is_not_released(scenario, fake_redis):
    fake_redis.set(lock_key("CL-test"), "someone-else")
    worker = _worker(scenario, fake_redis)
    assert worker.handle(_request(scenario, "sc-2")) is None
    assert fake_redis.data[lock_key("CL-test")] == "someone-else"


def test_deadline_spent_before_solving_times_out(scenario):
    class Slow(InMemoryProvider):
        def context(self, request):
            time.sleep(1.05)
            return super().context(request)

    worker = SolveWorker(Slow(scenario.engine, scenario.forecast, scenario.sim.service_date), MemoryBus(), paths=50)
    out = worker.handle(_request(scenario, "sc-3", deadline=1))
    assert out["status"] == "TIMEOUT_NO_PLAN" and out["options"] == []


def test_reserves_only_request_has_no_plan(scenario):
    worker = _worker(scenario)
    out = worker.handle(_request(scenario, "sc-4", crews=scenario.world.reserves("ATL")[:2]))
    assert out["status"] == "NO_LEGAL_PLAN" and out["binding_rules"] == ["NO_DUTY_TODAY"]


def test_app_solves_and_skips_repeats(scenario):
    client = TestClient(create_app(_worker(scenario)))
    body = _request(scenario, "sc-5")
    first = client.post("/solve", json=body)
    assert first.status_code == 200 and first.json()["status"] in ("OPTIMAL", "FEASIBLE")
    assert client.post("/solve", json=body).json()["skipped"] is True  # the same event again
    anew = {k: v for k, v in body.items() if k not in ("event_id", "occurred_at")}
    assert client.post("/solve", json=anew).json()["options"]  # a request of its own: solved again
    assert client.post("/solve", json={"scenario_id": "x"}).status_code == 422


def test_timing_measure_writes_json(tmp_path):
    result = timing.measure(seed=7, repeats=1, paths=200, deadline_s=30, workers=2)
    assert result["problems"] and result["storm"]["hub"] == "ATL"
    for p in result["problems"]:
        assert p["status"] in ("OPTIMAL", "FEASIBLE") and p["total_seconds_worst_of_runs"] < 30
    path = timing.write(result, tmp_path / "timing.json")
    assert path.exists()
