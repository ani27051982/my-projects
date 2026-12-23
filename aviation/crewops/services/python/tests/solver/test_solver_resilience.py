# Author: Animesh Kumar Dubey
"""Redis down: the solver still answers, with a lock held in this process instead of Redis."""

from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus, envelope
from crewops.common.resilience import BreakerState
from crewops.solver.service import build_default
from crewops.solver.worker import InMemoryProvider, SolveWorker


class DownRedis:
    def get(self, name):
        raise ConnectionError("redis down")

    def set(self, name, value, ex=None, nx=False):
        raise ConnectionError("redis down")

    def eval(self, *args):
        raise ConnectionError("redis down")


def _request(scenario, scenario_id):
    return envelope(
        {
            "scenario_id": scenario_id,
            "cluster_id": "CL-down",
            "crew_ids": scenario.at_risk,
            "deadline_s": 20,
            "roster_version": 1,
        }
    )


def test_redis_down_solves_with_a_local_lock(scenario):
    provider = InMemoryProvider(scenario.engine, scenario.forecast, scenario.sim.service_date, "down")
    worker = SolveWorker(provider, MemoryBus(), DownRedis(), paths=200)
    out = worker.handle(_request(scenario, "sc-down-1"))
    assert out is not None and out["status"] in ("OPTIMAL", "FEASIBLE")
    assert worker._local_locks == set()  # released after the solve
    assert worker.handle(_request(scenario, "sc-down-1")) is None  # duplicate caught in memory
    assert worker.redis.breaker.state is BreakerState.OPEN
    worker._local_locks.add("CL-down")  # another solve of the cluster runs in this process
    assert worker.handle(_request(scenario, "sc-down-2")) is None
    degraded = worker.metrics.registry.get_sample_value(
        "crewops_events_total",
        {"service": "recovery-solver", "topic": "recovery.requested.v1", "outcome": "lock_degraded"},
    )
    assert degraded == 2
    assert worker.breakers == [worker.redis.breaker]


def test_default_factory(fake_redis, monkeypatch):
    monkeypatch.setenv("PATHS", "100")
    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    client = TestClient(build_default(fake_redis))
    assert client.get("/health/breakers").json()["breakers"][0]["name"] == "redis-solver"
    assert client.get("/health/live").json() == {"status": "UP"}
