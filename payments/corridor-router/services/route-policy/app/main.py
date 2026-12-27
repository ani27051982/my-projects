# Author: Animesh Kumar Dubey
"""FastAPI app for the route policy service."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Annotated

import redis
from fastapi import Depends, FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from app.catalog import CORRIDORS, PARTNERS, RAILS
from app.config import Settings
from app.features import Context, Route
from app.fx import FxSpreadForecaster, load_forecaster
from app.fx_feed import LiveSpread
from app.guardrails import NoRouteAvailable, choose_route
from app.health import HealthMonitor
from app.online_features import FeatureServerClient, SharedHealth
from app.policy import NeuralLinearPolicy
from app.reasons import EmbeddingNormaliser, Normaliser, RuleNormaliser, VllmNormaliser
from app.rollout import Rollout
from app.security import ADMIN, CALLER, ServiceAuth
from app.shared_state import LocalSwitches, RedisSwitches, Switches, SwitchStore, connect
from app.telemetry import SERVICE_NAME, Metrics, otlp_exporter, setup_logging, setup_tracing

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
    status: str | None = None  # the payout API's word for the result, such as HARD_FAILED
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


def create_app(
    settings: Settings | None = None,
    policy: NeuralLinearPolicy | None = None,
    normaliser: Normaliser | None = None,
    candidate: NeuralLinearPolicy | None = None,
    forecaster: FxSpreadForecaster | None = None,
    feature_client: FeatureServerClient | None = None,
    span_exporter=None,
    switches: SwitchStore | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Corridor Router route policy", version="0.3.0")
    metrics = Metrics()
    local_health = HealthMonitor()
    if feature_client is None and settings.feature_server_url:
        feature_client = FeatureServerClient(settings.feature_server_url)
    rollout = Rollout()
    if switches is None:
        initial = Switches(settings.kill_switch, settings.rollout_mode, settings.canary_percent)
        switches = (
            RedisSwitches(connect(settings.redis_url), initial)
            if settings.redis_url
            else LocalSwitches(initial)
        )
    auth = ServiceAuth(settings.oidc_jwks_url, settings.oidc_issuer, settings.oidc_audience)
    state = {
        "policy": policy
        if policy is not None
        else load_policy(settings.model_path, settings.model_backend),
        "candidate": candidate
        if candidate is not None
        else load_policy(settings.candidate_model_path, settings.model_backend),
        "forecaster": forecaster or load_forecaster(settings.fx_model_path),
        "live_spread": LiveSpread(connect(settings.redis_url)) if settings.redis_url else None,
        "health": SharedHealth(feature_client, local_health) if feature_client else local_health,
        "normaliser": normaliser or build_normaliser(settings),
    }

    def current() -> Switches:
        """Apply what operators decided on any replica, then return it."""
        value = switches.read()
        rollout.configure(value.rollout_mode, value.canary_percent)
        candidate_now = state["candidate"]
        if candidate_now is not None and value.promoted == candidate_now.version:
            state["policy"], state["candidate"] = candidate_now, None
        return value

    def change(**changes) -> Switches:
        try:
            switches.update(**changes)
        except redis.RedisError as exc:
            raise HTTPException(503, "Redis is unavailable, so nothing was changed") from exc
        return current()

    guards = [
        part.guard for part in (feature_client, state["normaliser"]) if hasattr(part, "guard")
    ]
    exporter = span_exporter or (
        otlp_exporter(settings.otel_endpoint) if settings.otel_endpoint else None
    )
    if exporter is not None:
        app.state.tracer_provider = setup_tracing(app, exporter)

    caller = [Depends(auth.require(CALLER))]
    admin = [Depends(auth.require(ADMIN))]

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/metrics")
    def prometheus_metrics() -> Response:
        for guard in guards:
            metrics.breaker_open.labels(guard.name).set(int(guard.open))
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/policy")
    def policy_info() -> dict:
        now = current()
        p = state["policy"]
        c = state["candidate"]
        return {
            "version": p.version if p else None,
            "candidate_version": c.version if c else None,
            "backend": "onnx" if p is not None and p.backend is not None else "numpy",
            "mode": "kill-switch" if now.kill_switch else ("bandit" if p else "rules-no-model"),
            "fx_forecaster": state["forecaster"].version,
            "health_source": "feast" if isinstance(state["health"], SharedHealth) else "local",
            "rollout": rollout.as_dict(),
            "known_corridors": list(CORRIDORS),
            "known_partners": list(PARTNERS),
            "known_rails": list(RAILS),
            "report": (p.metadata.get("report") if p else None),
        }

    @app.post("/v1/route", dependencies=caller)
    def route(req: RouteRequest) -> dict:
        started = time.perf_counter()
        now = current()
        ctx = Context(**req.context.model_dump())
        routes = [Route(**c.model_dump()) for c in req.candidates]
        try:
            choice = choose_route(
                ctx,
                routes,
                req.request_id,
                state["policy"],
                state["health"],
                kill_switch=now.kill_switch,
                exclude=frozenset(req.exclude),
                forecaster=state["forecaster"],
                candidate=state["candidate"],
                rollout=rollout,
                live_spread=state["live_spread"],
            )
        except NoRouteAvailable as exc:
            metrics.no_route.inc()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        metrics.latency.observe(time.perf_counter() - started)
        metrics.decisions.labels(choice.mode, choice.policy_version).inc()
        if choice.explored:
            metrics.explored.inc()
        return {"request_id": req.request_id, **choice.__dict__}

    @app.post("/v1/fx/forecast", dependencies=caller)
    def fx_forecast(req: FxIn) -> dict:
        ctx = Context(**req.context.model_dump())
        routes = [Route(**c.model_dump()) for c in req.candidates]
        forecaster = state["forecaster"]
        forecasts = forecaster.forecast(ctx, routes)
        if state["live_spread"] is not None:
            forecasts = state["live_spread"].adjust(ctx.corridor, forecasts)
        return {
            "version": forecaster.version,
            "live": state["live_spread"] is not None,
            "forecasts": {k: v.as_dict() for k, v in forecasts.items()},
        }

    @app.post("/v1/outcomes", dependencies=caller)
    def outcome(o: OutcomeIn) -> dict:
        # A closed account or a wrong name says nothing about how well the partner works.
        if o.status == "HARD_FAILED":
            health = local_health.get(o.route_id)
        else:
            health = local_health.record(o.route_id, o.success, o.latency_ms)
        metrics.outcomes.labels(o.route_id, "success" if o.success else "failure").inc()
        body: dict = {"health": health.as_dict()}
        if not o.success and o.reason_text:
            reason = state["normaliser"].normalise(o.reason_text)
            metrics.reasons.labels(reason.iso_code, reason.source, str(reason.needs_review)).inc()
            body["reason"] = reason.as_dict()
        return body

    @app.get("/v1/partners/health", dependencies=caller)
    def partners_health() -> list[dict]:
        return local_health.snapshot()

    @app.post("/v1/reasons/normalise", dependencies=caller)
    def normalise(r: ReasonIn) -> dict:
        return state["normaliser"].normalise(r.text).as_dict()

    @app.post("/v1/admin/kill-switch", dependencies=admin)
    def kill_switch(enabled: bool) -> dict:
        return {"kill_switch": change(kill_switch=enabled).kill_switch}

    @app.get("/v1/admin/rollout", dependencies=admin)
    def get_rollout() -> dict:
        current()
        return rollout.as_dict()

    @app.post("/v1/admin/rollout", dependencies=admin)
    def set_rollout(body: RolloutIn) -> dict:
        if body.mode != "off" and state["candidate"] is None:
            raise HTTPException(status_code=409, detail="no candidate policy is loaded")
        change(rollout_mode=body.mode, canary_percent=body.canary_percent)
        return rollout.as_dict()

    @app.post("/v1/admin/rollout/promote", dependencies=admin)
    def promote_candidate() -> dict:
        if state["candidate"] is None:
            raise HTTPException(status_code=409, detail="no candidate policy is loaded")
        change(promoted=state["candidate"].version, rollout_mode="off", canary_percent=0)
        return {"version": state["policy"].version}

    return app


setup_logging(SERVICE_NAME)
app = create_app()
