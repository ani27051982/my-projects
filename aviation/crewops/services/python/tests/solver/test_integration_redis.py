"""Integration tests against a real Redis in a container: the risk board and the solve lock."""

# Author: Animesh Kumar Dubey
import pytest

from crewops.common.bus import MemoryBus, envelope
from crewops.risk.publisher import RiskPublisher, read_latest
from crewops.solver.worker import InMemoryProvider, SolveWorker, idem_key, lock_key

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def redis_client():
    redis_mod = pytest.importorskip("testcontainers.redis")
    try:
        container = redis_mod.RedisContainer("redis:7-alpine")
        container.start()
    except Exception as exc:  # noqa: BLE001 - no Docker means skip, not fail
        pytest.skip(f"Docker not available: {exc}")
    try:
        yield container.get_client(decode_responses=True)
    finally:
        container.stop()


def test_board_pointer_swap_on_real_redis(scenario, redis_client):
    publisher = RiskPublisher(MemoryBus(), redis_client)
    run = scenario.engine.run(scenario.forecast, run_id="it-run")
    assert publisher.publish(run) is not None
    board = read_latest(redis_client)
    assert board["run_id"] == "it-run" and len(board["items"]) == len(run.items)
    assert 7200 <= redis_client.ttl("risk:latest") <= 7920


def test_solve_lock_and_idempotency_on_real_redis(scenario, redis_client):
    provider = InMemoryProvider(scenario.engine, scenario.forecast, scenario.sim.service_date, "it")
    worker = SolveWorker(provider, MemoryBus(), redis_client, paths=200)
    redis_client.set(lock_key("CL-it"), "other", nx=True, ex=90)
    req = envelope(
        {
            "scenario_id": "it-1",
            "cluster_id": "CL-it",
            "crew_ids": scenario.at_risk,
            "deadline_s": 30,
            "roster_version": 3,
        }
    )
    assert worker.handle(req) is None
    assert redis_client.get(lock_key("CL-it")) == "other"
    redis_client.delete(lock_key("CL-it"))
    out = worker.handle(req)
    assert out is not None and out["status"] in ("OPTIMAL", "FEASIBLE")
    assert redis_client.get(lock_key("CL-it")) is None
    assert redis_client.get(idem_key(req["event_id"])) == out["event_id"]
    assert 0 < redis_client.ttl(idem_key(req["event_id"])) <= 86400
    worker._release("CL-it", "not-mine")
