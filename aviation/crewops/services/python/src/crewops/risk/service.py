"""FastAPI app for the risk-engine service."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from fastapi import Body, FastAPI, HTTPException
from jsonschema import ValidationError

from crewops.common import contracts
from crewops.common.bus import envelope
from crewops.common.http_guards import LoadShedder, PriorityRules, shedder_from_env
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.risk.engine import RiskEngine
from crewops.risk.publisher import RiskPublisher, read_latest

FORECAST_TOPIC = "delay.forecast.v1"
# Under overload the board reads (cheap, repeatable, cached by clients) go first; a run is NORMAL.
SHED_RULES = PriorityRules(low=[("GET", r"^/")])
DEFAULT_MAX_CONCURRENCY = 32


class RiskService:
    def __init__(self, engine: RiskEngine, publisher: RiskPublisher) -> None:
        self.engine = engine
        self.publisher = publisher

    def handle_forecast(self, event: dict[str, Any]) -> dict[str, Any]:
        """Bus handler for delay.forecast.v1: score the run and publish it."""
        contracts.validate(FORECAST_TOPIC, event)
        run = self.engine.run(event)
        published = self.publisher.publish(run)
        self.publisher.metrics.observe("run", run.elapsed_s)
        return {"run_id": run.run_id, "published": published is not None, "items": len(run.items),
                "clusters": {k: len(v) for k, v in run.clusters.items()}, "elapsed_s": round(run.elapsed_s, 3)}


def create_app(engine: RiskEngine, publisher: RiskPublisher, metrics: Metrics | None = None,
               shedder: LoadShedder | None = None) -> FastAPI:
    service = RiskService(engine, publisher)
    metrics = metrics or publisher.metrics
    shedder = shedder or shedder_from_env("risk-engine", DEFAULT_MAX_CONCURRENCY, metrics)
    app = base_app("risk-engine", metrics, breakers=lambda: publisher.breakers, shedder=shedder,
                   shed_rules=SHED_RULES)
    app.state.service = service

    @app.post("/runs")
    def run(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            return service.handle_forecast(envelope(body))
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/board/latest")
    def latest() -> dict[str, Any]:
        if publisher.redis is None:
            raise HTTPException(status_code=503, detail="no board store")
        try:
            board = read_latest(publisher.redis)
        except Exception as exc:  # noqa: BLE001 - Redis down or its circuit open
            raise HTTPException(status_code=503, detail=f"board store unavailable: {exc}") from exc
        if board is None:
            raise HTTPException(status_code=404, detail="no board yet")
        return {**board, "stale": publisher.stale}

    return app


def build_default() -> FastAPI:
    """App factory for `crewops serve risk`: the simulated airline (SIM_SEED) until the roster store is wired,
    Redis from REDIS_URL behind a circuit breaker, Kafka when KAFKA_BOOTSTRAP is set."""
    return create_app(*build_parts())


def build_parts(redis_client: Any = None) -> tuple[RiskEngine, RiskPublisher]:
    import os

    from crewops.common.bus import bus_from_env
    from crewops.common.config import Settings
    from crewops.data.crews import build_world
    from crewops.data.network_sim import NetworkConfig, build_network

    settings = Settings()
    if redis_client is None:
        import redis

        redis_client = redis.Redis.from_url(settings.redis_url, socket_timeout=1)
    world = build_world(build_network(NetworkConfig(seed=int(os.environ.get("SIM_SEED", "7")), days=3)))
    engine = RiskEngine(world, paths=settings.paths, threshold=settings.risk_threshold)
    return engine, RiskPublisher(bus_from_env(), redis_client, metrics=Metrics("risk-engine"))
