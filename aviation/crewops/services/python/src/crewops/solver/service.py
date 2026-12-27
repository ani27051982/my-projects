"""recovery-solver: recovery.requested.v1 in, recovery.options.v1 out.

- Kafka (KAFKA_BOOTSTRAP set): consumes recovery.requested.v1 in group `recovery-solver` (the group KEDA scales on),
  and roster.changed.v1 in a group of its own per replica, so plans start from roster-service's current roster. A
  request for a newer version than this replica holds waits for it, and ends without a plan (ROSTER_BEHIND) after that.
  SolveWorker keeps its rules: one solve per cluster (a request for a locked cluster is read again after a
  pause), a request already answered (same event id) is skipped, and the solve stays inside deadline_s. A request
  that fails its contract goes to recovery.requested.v1.dlq.
- HTTP: POST /solve with the same body (and an optional Idempotency-Key).
The delays to plan against are the forecast the risk run scored (risk:forecast:{runId}, the run named in the
request's risk_ids), and the plan starts at that forecast's time (its occurred_at). Without one the answer holds no
plan (NO_FORECAST). Only a demo without Kafka falls back to the simulated storm day.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from jsonschema import ValidationError

from crewops.common.bus import envelope
from crewops.common.consumers import (
    ConsumeFn,
    ConsumerRunner,
    broadcast_group,
    consumer_lifespan,
    group_id,
    kafka_consumers,
    runners_ready,
)
from crewops.common.http_guards import LoadShedder, PriorityRules, shedder_from_env
from crewops.common.idempotency import IdempotencyStore, respond
from crewops.common.resilience import CircuitOpenError
from crewops.common.web import base_app
from crewops.data.roster_sync import TOPIC as ROSTER_TOPIC
from crewops.data.roster_sync import RosterSync
from crewops.risk.engine import RiskEngine, forecast_time_s
from crewops.risk.service import read_forecast
from crewops.solver.worker import (
    IN_TOPIC,
    ClusterLocked,
    ForecastMissing,
    RosterProvider,
    SolveContext,
    SolveWorker,
)

log = logging.getLogger(__name__)


def run_of(risk_ids: list[str]) -> str | None:
    """The risk run named in risk ids ({runId}:{crewId}:{type}); the newest-looking one when they differ."""
    runs = sorted({r.rsplit(":", 2)[0] for r in risk_ids if r.count(":") >= 2})
    return runs[-1] if runs else None


@dataclass
class StoredForecastProvider:
    """Plans against the forecast the risk run scored, read from Redis, from the time that forecast was made.
    Without one it raises ForecastMissing, unless a demo gave a `fallback` day."""

    engine: RiskEngine
    redis: Any
    fallback: RosterProvider | None = None

    def context(self, request: dict[str, Any]) -> SolveContext:
        run_id = run_of(list(request.get("risk_ids") or []))
        forecast = None
        if run_id is not None and self.redis is not None:
            forecast = _read(self.redis, run_id)
        if forecast is not None:
            try:
                at = forecast_time_s(forecast)
            except ValueError as exc:
                raise ForecastMissing(f"forecast of risk run {run_id}: {exc}") from exc
            return SolveContext(self.engine, self.engine.day_of(forecast), forecast, str(run_id), at, at)
        if self.fallback is None:
            raise ForecastMissing(f"no stored forecast for risk run {run_id}")
        log.warning("no stored forecast for risk run %s; planning against the fallback day", run_id)
        return self.fallback.context(request)


def _read(redis: Any, run_id: str) -> dict[str, Any] | None:
    try:
        return read_forecast(redis, run_id)
    except Exception as exc:  # noqa: BLE001 - Redis down or its circuit open: as if there were none
        log.warning("stored forecast for %s unreadable: %s", run_id, exc)
        return None


class SolveConsumer:
    """recovery.requested.v1 handler: a locked cluster raises ClusterLocked, which the consumer retries. `sync`
    applies roster.changed.v1 to the engine's crew world."""

    def __init__(self, worker: SolveWorker, sync: RosterSync | None = None) -> None:
        self.worker = worker
        self.sync = sync
        self.last: dict[str, Any] | None = None

    def handle(self, topic: str, event: dict[str, Any]) -> dict[str, Any] | None:
        out = self.worker.handle(event, raise_if_locked=True)
        if out is not None:
            self.last = {"scenario_id": out["scenario_id"], "status": out["status"], "options": len(out["options"])}
            log.info(
                "options for %s: %s, %d plan(s)",
                out["scenario_id"],
                out["status"],
                len(out["options"]),
                extra={"scenario_id": out["scenario_id"]},
            )
        return out


# A recovery solve request is never shed; health and metrics are exempt anyway; every read is LOW.
SHED_RULES = PriorityRules(critical=[("POST", r"^/solve$")], low=[("GET", r"^/")])
DEFAULT_MAX_CONCURRENCY = 16


def create_app(
    worker: SolveWorker,
    shedder: LoadShedder | None = None,
    idempotency: IdempotencyStore | None = None,
    consumer: SolveConsumer | None = None,
    consumers: list[ConsumerRunner] | None = None,
) -> FastAPI:
    shedder = shedder or shedder_from_env("recovery-solver", DEFAULT_MAX_CONCURRENCY, worker.metrics)
    idempotency = idempotency or IdempotencyStore("recovery-solver", worker.redis, metrics=worker.metrics)
    runners = consumers or []
    app = base_app(
        "recovery-solver",
        worker.metrics,
        ready=lambda: runners_ready(runners),
        breakers=lambda: [*worker.breakers, idempotency.redis],
        shedder=shedder,
        shed_rules=SHED_RULES,
        lifespan=consumer_lifespan(runners),
    )
    app.state.worker, app.state.idempotency, app.state.consumers = worker, idempotency, runners

    @app.get("/consumer")
    def consumer_state() -> dict[str, Any]:
        if consumer is None:
            raise HTTPException(status_code=404, detail="no bus consumer (KAFKA_BOOTSTRAP unset)")
        return {
            "last": consumer.last,
            "roster": consumer.sync.status() if consumer.sync else None,
            "consumers": [r.status() for r in runners],
        }

    def run(body: dict[str, Any]) -> dict[str, Any]:
        try:
            out = worker.handle(envelope(body))
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        if out is None:
            return {"skipped": True, "reason": "duplicate or another solve holds the cluster lock"}
        return out

    @app.post("/solve")
    def solve(
        body: dict[str, Any] = Body(...), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")
    ) -> JSONResponse:
        """recovery.requested.v1 body; without an event_id it gets a new one, so it is a request of its own. With an
        Idempotency-Key, a repeated request gets the first answer back."""
        return respond(idempotency, idempotency_key, body, lambda: run(body))

    return app


def build_consumers(
    consumer: SolveConsumer, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> list[ConsumerRunner]:
    retry = {"retry_on": (ClusterLocked, CircuitOpenError), "pause_s": 2.0}
    specs: list[tuple[str, str, list[str], Any, dict[str, Any]]] = [
        ("requests", group_id("recovery-solver", env), [IN_TOPIC], consumer.handle, retry)
    ]
    if consumer.sync is not None:  # this replica's own feed of approved roster changes
        specs.append(
            ("roster", broadcast_group("recovery-solver"), [ROSTER_TOPIC], consumer.sync.handle, {"commit": False})
        )
    return kafka_consumers("recovery-solver", specs, consumer.worker.metrics, env, consume)


def build_default(
    redis_client: Any = None, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> FastAPI:
    """App factory for `crewops serve solver`: the simulated airline (SIM_SEED), Redis from REDIS_URL behind a
    circuit breaker, Kafka when KAFKA_BOOTSTRAP is set. Without Kafka it is a demo: a request without a stored
    forecast is then planned on one simulated storm day (SIM_STORM_HUB). The live service refuses it."""
    import os

    from crewops.common.bus import bus_from_env
    from crewops.common.config import Settings
    from crewops.data.crews import build_world
    from crewops.data.network_sim import NetworkConfig, Storm, build_network, forecast_payload, simulate_day
    from crewops.risk.engine import RiskEngine
    from crewops.solver.worker import InMemoryProvider

    settings = Settings()
    env = dict(os.environ) if env is None else env
    if redis_client is None:
        import redis

        redis_client = redis.Redis.from_url(settings.redis_url, socket_timeout=1)
    seed, hub = int(os.environ.get("SIM_SEED", "7")), os.environ.get("SIM_STORM_HUB", "ATL")
    net = build_network(NetworkConfig(seed=seed, days=3))
    sim = simulate_day(net, 1, [Storm(hub, 15, 4, 120.0)] if hub else [])
    run_id = f"sim-{seed}"
    engine = RiskEngine(build_world(net), paths=settings.paths, threshold=settings.risk_threshold)
    fallback = InMemoryProvider(engine, forecast_payload(sim.forecasts, run_id), sim.service_date, run_id)
    worker = SolveWorker(
        fallback,
        bus_from_env(),
        redis_client,
        workers=int(os.environ.get("WORKERS", "8")),
        max_plans=int(os.environ.get("MAX_PLANS", "3")),
        paths=settings.paths,
    )
    live = bool(env.get("KAFKA_BOOTSTRAP", ""))
    worker.provider = StoredForecastProvider(engine, worker.redis, None if live else fallback)
    sync = RosterSync(engine)
    if live:
        worker.roster = sync
    consumer = SolveConsumer(worker, sync)
    runners = build_consumers(consumer, env, consume)
    return create_app(worker, consumer=consumer if runners else None, consumers=runners)
