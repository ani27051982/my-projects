"""Shared FastAPI pieces: health probes and the Prometheus endpoint."""
# Author: Animesh Kumar Dubey
from collections.abc import Callable

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from crewops.common.telemetry import Metrics


def base_app(title: str, metrics: Metrics, ready: Callable[[], bool] = lambda: True) -> FastAPI:
    app = FastAPI(title=title)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "UP"}

    @app.get("/health/ready")
    def readiness(response: Response) -> dict[str, str]:
        if ready():
            return {"status": "UP"}
        response.status_code = 503
        return {"status": "DOWN"}

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return app
