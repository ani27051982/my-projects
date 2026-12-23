"""Shared FastAPI pieces: health probes, circuit-breaker state and the Prometheus endpoint."""
# Author: Animesh Kumar Dubey
from collections.abc import Callable, Iterable
from typing import Any

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from crewops.common.resilience import BreakerState, CircuitBreaker, breakers_of
from crewops.common.telemetry import Metrics

BreakerSource = Callable[[], Iterable[Any]] | Iterable[Any] | None


def breaker_report(breakers: list[CircuitBreaker]) -> dict[str, Any]:
    """UP when every breaker is closed; DEGRADED while any is open or half-open (the fallbacks answer)."""
    snaps = [b.snapshot() for b in breakers]
    degraded = any(s["state"] != BreakerState.CLOSED.name for s in snaps)
    return {"status": "DEGRADED" if degraded else "UP", "breakers": snaps}


def base_app(title: str, metrics: Metrics, ready: Callable[[], bool] = lambda: True,
             breakers: BreakerSource = None) -> FastAPI:
    """`breakers` is a list of breakers (or objects holding them) or a callable returning one, read on
    every request. An open breaker never fails readiness: each one has a fallback, so the service answers."""
    app = FastAPI(title=title)

    def current() -> list[CircuitBreaker]:
        source = breakers() if callable(breakers) and not isinstance(breakers, CircuitBreaker) else breakers
        return breakers_of(source)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "UP"}

    @app.get("/health/ready")
    def readiness(response: Response) -> dict[str, str]:
        if ready():
            return {"status": "UP"}
        response.status_code = 503
        return {"status": "DOWN"}

    @app.get("/health/breakers")
    def breaker_states() -> dict[str, Any]:
        return breaker_report(current())

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return app
