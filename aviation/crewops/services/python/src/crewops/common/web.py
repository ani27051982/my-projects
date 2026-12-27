"""Shared FastAPI pieces: health probes, circuit-breaker state, the Prometheus endpoint, and the middleware every
service gets (correlation id and trace context for the logs, the caller's token; caller rate limit and load
shedding when asked)."""

# Author: Animesh Kumar Dubey
from collections.abc import Callable, Iterable
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from crewops.common.auth import AuthMiddleware, verifier_from_env
from crewops.common.bus import DeliveryError
from crewops.common.http_guards import (
    LoadShedder,
    LoadSheddingMiddleware,
    PriorityRules,
    RateLimitMiddleware,
    limiter_from_env,
)
from crewops.common.logs import RequestContextMiddleware
from crewops.common.resilience import BreakerState, CircuitBreaker, RateLimiter, breakers_of
from crewops.common.telemetry import Metrics

BreakerSource = Callable[[], Iterable[Any]] | Iterable[Any] | None


def breaker_report(breakers: list[CircuitBreaker]) -> dict[str, Any]:
    """UP when every breaker is closed; DEGRADED while any is open or half-open (the fallbacks answer)."""
    snaps = [b.snapshot() for b in breakers]
    degraded = any(s["state"] != BreakerState.CLOSED.name for s in snaps)
    return {"status": "DEGRADED" if degraded else "UP", "breakers": snaps}


def base_app(
    title: str,
    metrics: Metrics,
    ready: Callable[[], bool] = lambda: True,
    breakers: BreakerSource = None,
    lifespan: Any = None,
    rate_limiter: RateLimiter | None = None,
    shedder: LoadShedder | None = None,
    shed_rules: PriorityRules | None = None,
) -> FastAPI:
    """`breakers` is a list of breakers (or objects holding them) or a callable returning one, read on
    every request. An open breaker never fails readiness: each one has a fallback, so the service answers.

    Middleware, outermost first: request context (X-Correlation-Id, trace ids), the caller rate limit
    (`rate_limiter`, else RATE_LIMIT_RPS from the environment), the token check (crewops.common.auth; on unless
    AUTH_ENABLED=false), then load shedding (`shedder` with `shed_rules`)."""
    app = FastAPI(title=title, lifespan=lifespan)
    rate_limiter = rate_limiter if rate_limiter is not None else limiter_from_env(title, metrics)
    if shedder is not None:
        app.add_middleware(LoadSheddingMiddleware, shedder=shedder, rules=shed_rules or PriorityRules())
    verifier = verifier_from_env()
    if verifier is not None:
        app.add_middleware(AuthMiddleware, verifier=verifier)
    if rate_limiter is not None:
        app.add_middleware(RateLimitMiddleware, limiter=rate_limiter)
    app.add_middleware(RequestContextMiddleware)
    app.state.rate_limiter, app.state.shedder = rate_limiter, shedder

    @app.exception_handler(DeliveryError)
    async def not_delivered(request: Request, exc: DeliveryError) -> JSONResponse:
        """The result is not on the bus, so the caller must not take the request as done."""
        return JSONResponse({"detail": f"not delivered: {exc}"}, status_code=503, headers={"Retry-After": "5"})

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

    @app.get("/health/load")
    def load_state() -> dict[str, Any]:
        out: dict[str, Any] = {"shedding": shedder.snapshot() if shedder is not None else None}
        if rate_limiter is not None:
            remaining, _, _ = rate_limiter.status()
            out["rate_limit"] = {
                "burst": rate_limiter.burst,
                "rate": rate_limiter.rate,
                "remaining": remaining,
                "rejected": rate_limiter.rejected,
            }
        return out

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return app
