"""FastAPI app for the recovery-solver service."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from jsonschema import ValidationError

from crewops.common.bus import envelope
from crewops.common.http_guards import LoadShedder, PriorityRules, shedder_from_env
from crewops.common.idempotency import IdempotencyStore, respond
from crewops.common.web import base_app
from crewops.solver.worker import SolveWorker

# A recovery solve request is never shed; health and metrics are exempt anyway; every read is LOW.
SHED_RULES = PriorityRules(critical=[("POST", r"^/solve$")], low=[("GET", r"^/")])
DEFAULT_MAX_CONCURRENCY = 16


def create_app(worker: SolveWorker, shedder: LoadShedder | None = None,
               idempotency: IdempotencyStore | None = None) -> FastAPI:
    shedder = shedder or shedder_from_env("recovery-solver", DEFAULT_MAX_CONCURRENCY, worker.metrics)
    idempotency = idempotency or IdempotencyStore("recovery-solver", worker.redis, metrics=worker.metrics)
    app = base_app("recovery-solver", worker.metrics, breakers=lambda: [*worker.breakers, idempotency.redis],
                   shedder=shedder, shed_rules=SHED_RULES)
    app.state.worker, app.state.idempotency = worker, idempotency

    def run(body: dict[str, Any]) -> dict[str, Any]:
        try:
            out = worker.handle(envelope(body))
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        if out is None:
            return {"skipped": True, "reason": "duplicate or another solve holds the cluster lock"}
        return out

    @app.post("/solve")
    def solve(body: dict[str, Any] = Body(...),
              idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> JSONResponse:
        """recovery.requested.v1 body. With an Idempotency-Key, a repeated request gets the first answer back."""
        return respond(idempotency, idempotency_key, body, lambda: run(body))

    return app


def build_default(redis_client: Any = None) -> FastAPI:
    """App factory for `crewops serve solver`: one simulated storm day (SIM_SEED, SIM_STORM_HUB) until the
    PostgreSQL roster provider is wired, Redis from REDIS_URL behind a circuit breaker, Kafka when
    KAFKA_BOOTSTRAP is set."""
    import os

    from crewops.common.bus import bus_from_env
    from crewops.common.config import Settings
    from crewops.data.crews import build_world
    from crewops.data.network_sim import NetworkConfig, Storm, build_network, forecast_payload, simulate_day
    from crewops.risk.engine import RiskEngine
    from crewops.solver.worker import InMemoryProvider

    settings = Settings()
    if redis_client is None:
        import redis

        redis_client = redis.Redis.from_url(settings.redis_url, socket_timeout=1)
    seed, hub = int(os.environ.get("SIM_SEED", "7")), os.environ.get("SIM_STORM_HUB", "ATL")
    net = build_network(NetworkConfig(seed=seed, days=3))
    sim = simulate_day(net, 1, [Storm(hub, 15, 4, 120.0)] if hub else [])
    run_id = f"sim-{seed}"
    engine = RiskEngine(build_world(net), paths=settings.paths, threshold=settings.risk_threshold)
    provider = InMemoryProvider(engine, forecast_payload(sim.forecasts, run_id), sim.service_date, run_id)
    worker = SolveWorker(provider, bus_from_env(), redis_client, workers=int(os.environ.get("WORKERS", "8")),
                         max_plans=int(os.environ.get("MAX_PLANS", "3")), paths=settings.paths)
    return create_app(worker)
