"""FastAPI app for the risk-engine service."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from fastapi import Body, FastAPI, HTTPException
from jsonschema import ValidationError

from crewops.common import contracts
from crewops.common.bus import envelope
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.risk.engine import RiskEngine
from crewops.risk.publisher import RiskPublisher, read_latest

FORECAST_TOPIC = "delay.forecast.v1"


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


def create_app(engine: RiskEngine, publisher: RiskPublisher, metrics: Metrics | None = None) -> FastAPI:
    service = RiskService(engine, publisher)
    app = base_app("risk-engine", metrics or publisher.metrics)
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
        board = read_latest(publisher.redis)
        if board is None:
            raise HTTPException(status_code=404, detail="no board yet")
        return {**board, "stale": publisher.stale}

    return app
