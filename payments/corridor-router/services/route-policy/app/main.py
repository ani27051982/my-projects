# Author: Animesh Kumar Dubey
"""FastAPI app for the route policy service."""

from __future__ import annotations

import hmac
import logging
import time
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from app.catalog import CORRIDORS, PARTNERS, RAILS
from app.config import Settings
from app.features import Context, Route
from app.fx import FxSpreadForecaster
from app.guardrails import NoRouteAvailable, choose_route
from app.health import HealthMonitor
from app.online_features import FeatureServerClient, SharedHealth
from app.policy import NeuralLinearPolicy
from app.reasons import EmbeddingNormaliser, Normaliser, RuleNormaliser, VllmNormaliser
from app.rollout import Rollout
from app.telemetry import Metrics, otlp_exporter, setup_tracing

log = logging.getLogger("route-policy")


class ContextIn(BaseModel):
    corridor: Annotated[str, Field(pattern=r"^[A-Z]{3}-[A-Z]{3}$")]
    amount: Annotated[float, Field(gt=0, le=10_000_000)]
    hour: Annotated[int, Field(ge=0, le=23)]
    weekday: bool
    purpose: str = "OTHER"
    merchant_tier: str = "STANDARD"


class RouteIn(BaseModel):
    route_id: Annotated[str, Field(min_length=1, max_length=64)]
    partner: str
    rail: str
    fee_bps: Annotated[float, Field(ge=0, le=1000)]
    fixed_fee: Annotated[float, Field(ge=0, le=1000)]
    nominal_hours: Annotated[float, Field(ge=0, le=240)]


class RouteRequest(BaseModel):
    request_id: Annotated[str, Field(min_length=1, max_length=128)]
    context: ContextIn
    candidates: Annotated[list[RouteIn], Field(min_length=1, max_length=16)]
    exclude: list[str] = []


class OutcomeIn(BaseModel):
    route_id: Annotated[str, Field(min_length=1, max_length=64)]
    success: bool
    latency_ms: Annotated[float, Field(ge=0)] = 0.0
    reason_text: Annotated[str | None, Field(max_length=1000)] = None


class ReasonIn(BaseModel):
    text: Annotated[str, Field(min_length=1, max_length=1000)]


class FxIn(BaseModel):
    context: ContextIn
    candidates: Annotated[list[RouteIn], Field(min_length=1, max_length=16)]


class RolloutIn(BaseModel):
    mode: Annotated[str, Field(pattern=r"^(off|shadow|canary)$")]
    canary_percent: Annotated[int, Field(ge=0, le=100)] = 0


def build_normaliser(settings: Settings) -> Normaliser:
    if settings.reason_mode == "vllm":
        return VllmNormaliser(settings.vllm_url, settings.vllm_model)
    if settings.reason_mode == "hf":
        from app.reasons import load_hf_encoder

        return EmbeddingNormaliser(load_hf_encoder(settings.hf_model))
    return RuleNormaliser()


def load_policy(path: Path | None, backend: str = "numpy") -> NeuralLinearPolicy | None:
    if path is None or not path.exists():
        log.warning("No model at %s; routing with the static rule", path)
        return None
    policy = NeuralLinearPolicy.load(path)
    onnx_path = path.with_suffix(".onnx")
    if backend == "onnx" and onnx_path.exists():
        from app.onnx_runtime import OnnxNetwork

        policy.backend = OnnxNetwork(onnx_path)
    return policy


def load_forecaster(path: Path | None) -> FxSpreadForecaster:
    if path is not None and path.exists():
        return FxSpreadForecaster.load(path)
    log.warning("No FX model at %s; using published average spreads", path)
    return FxSpreadForecaster()


def create_app(
    settings: Settings | None = None,
    policy: NeuralLinearPolicy | None = None,
    normaliser: Normaliser | None = None,
    candidate: NeuralLinearPolicy | None = None,
    forecaster: FxSpreadForecaster | None = None,
    feature_client: FeatureServerClient | None = None,
    span_exporter=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Corridor Router route policy", version="0.2.0")
    metrics = Metrics()
    local_health = HealthMonitor()
    if feature_client is None and settings.feature_server_url:
        feature_client = FeatureServerClient(settings.feature_server_url)
    rollout = Rollout()
    rollout.configure(settings.rollout_mode, settings.canary_percent)
    state = {
        "policy": policy
        if policy is not None
        else load_policy(settings.model_path, settings.model_backend),
        "candidate": candidate
        if candidate is not None
        else load_policy(settings.candidate_model_path, settings.model_backend),
        "forecaster": forecaster or load_forecaster(settings.fx_model_path),
        "health": SharedHealth(feature_client, local_health) if feature_client else local_health,
        "normaliser": normaliser or build_normaliser(settings),
        "kill_switch": settings.kill_switch,
    }
    exporter = span_exporter or (
        otlp_exporter(settings.otel_endpoint) if settings.otel_endpoint else None
    )
    if exporter is not None:
        app.state.tracer_provider = setup_tracing(app, exporter)

    def require_admin(x_admin_token: Annotated[str | None, Header()] = None) -> None:
        expected = settings.admin_token
        if expected and not hmac.compare_digest((x_admin_token or "").encode(), expected.encode()):
            raise HTTPException(status_code=401, detail="admin token required")

    admin = [Depends(require_admin)]

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/metrics")
    def prometheus_metrics() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/policy")
    def policy_info() -> dict:
        p = state["policy"]
        c = state["candidate"]
        return {
            "version": p.version if p else None,
            "candidate_version": c.version if c else None,
            "backend": "onnx" if p is not None and p.backend is not None else "numpy",
            "mode": "kill-switch"
            if state["kill_switch"]
            else ("bandit" if p else "rules-no-model"),
            "fx_forecaster": state["forecaster"].version,
            "health_source": "feast" if isinstance(state["health"], SharedHealth) else "local",
            "rollout": rollout.as_dict(),
            "known_corridors": list(CORRIDORS),
            "known_partners": list(PARTNERS),
            "known_rails": list(RAILS),
            "report": (p.metadata.get("report") if p else None),
        }

    @app.post("/v1/route")
    def route(req: RouteRequest) -> dict:
        started = time.perf_counter()
        ctx = Context(**req.context.model_dump())
        routes = [Route(**c.model_dump()) for c in req.candidates]
        try:
            choice = choose_route(
                ctx,
                routes,
                req.request_id,
                state["policy"],
                state["health"],
                kill_switch=state["kill_switch"],
                exclude=frozenset(req.exclude),
                forecaster=state["forecaster"],
                candidate=state["candidate"],
                rollout=rollout,
            )
        except NoRouteAvailable as exc:
            metrics.no_route.inc()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        metrics.latency.observe(time.perf_counter() - started)
        metrics.decisions.labels(choice.mode, choice.policy_version).inc()
        if choice.explored:
            metrics.explored.inc()
        return {"request_id": req.request_id, **choice.__dict__}

    @app.post("/v1/fx/forecast")
    def fx_forecast(req: FxIn) -> dict:
        ctx = Context(**req.context.model_dump())
        routes = [Route(**c.model_dump()) for c in req.candidates]
        forecaster = state["forecaster"]
        return {
            "version": forecaster.version,
            "forecasts": {k: v.as_dict() for k, v in forecaster.forecast(ctx, routes).items()},
        }

    @app.post("/v1/outcomes")
    def outcome(o: OutcomeIn) -> dict:
        health = local_health.record(o.route_id, o.success, o.latency_ms)
        metrics.outcomes.labels(o.route_id, "success" if o.success else "failure").inc()
        body: dict = {"health": health.as_dict()}
        if not o.success and o.reason_text:
            reason = state["normaliser"].normalise(o.reason_text)
            metrics.reasons.labels(reason.iso_code, reason.source, str(reason.needs_review)).inc()
            body["reason"] = reason.as_dict()
        return body

    @app.get("/v1/partners/health")
    def partners_health() -> list[dict]:
        return local_health.snapshot()

    @app.post("/v1/reasons/normalise")
    def normalise(r: ReasonIn) -> dict:
        return state["normaliser"].normalise(r.text).as_dict()

    @app.post("/v1/admin/kill-switch", dependencies=admin)
    def kill_switch(enabled: bool) -> dict:
        state["kill_switch"] = enabled
        return {"kill_switch": enabled}

    @app.get("/v1/admin/rollout", dependencies=admin)
    def get_rollout() -> dict:
        return rollout.as_dict()

    @app.post("/v1/admin/rollout", dependencies=admin)
    def set_rollout(body: RolloutIn) -> dict:
        if body.mode != "off" and state["candidate"] is None:
            raise HTTPException(status_code=409, detail="no candidate policy is loaded")
        rollout.configure(body.mode, body.canary_percent)
        return rollout.as_dict()

    @app.post("/v1/admin/rollout/promote", dependencies=admin)
    def promote_candidate() -> dict:
        if state["candidate"] is None:
            raise HTTPException(status_code=409, detail="no candidate policy is loaded")
        state["policy"], state["candidate"] = state["candidate"], None
        rollout.configure("off")
        return {"version": state["policy"].version}

    return app


app = create_app()
