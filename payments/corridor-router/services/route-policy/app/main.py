# Author: Animesh Kumar Dubey
"""FastAPI app for the route policy service."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.catalog import CORRIDORS, PARTNERS, RAILS
from app.config import Settings
from app.features import Context, Route
from app.guardrails import NoRouteAvailable, choose_route
from app.health import HealthMonitor
from app.policy import NeuralLinearPolicy
from app.reasons import Normaliser, RuleNormaliser, VllmNormaliser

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


def build_normaliser(settings: Settings) -> Normaliser:
    if settings.reason_mode == "vllm":
        return VllmNormaliser(settings.vllm_url, settings.vllm_model)
    return RuleNormaliser()


def load_policy(settings: Settings) -> NeuralLinearPolicy | None:
    if settings.model_path.exists():
        return NeuralLinearPolicy.load(settings.model_path)
    log.warning("No model at %s; routing with the static rule", settings.model_path)
    return None


def create_app(
    settings: Settings | None = None,
    policy: NeuralLinearPolicy | None = None,
    normaliser: Normaliser | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Corridor Router route policy", version="0.1.0")
    state = {
        "policy": policy if policy is not None else load_policy(settings),
        "health": HealthMonitor(),
        "normaliser": normaliser or build_normaliser(settings),
        "kill_switch": settings.kill_switch,
    }

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/v1/policy")
    def policy_info() -> dict:
        p = state["policy"]
        return {
            "version": p.version if p else None,
            "mode": "kill-switch"
            if state["kill_switch"]
            else ("bandit" if p else "rules-no-model"),
            "known_corridors": list(CORRIDORS),
            "known_partners": list(PARTNERS),
            "known_rails": list(RAILS),
            "report": (p.metadata.get("report") if p else None),
        }

    @app.post("/v1/route")
    def route(req: RouteRequest) -> dict:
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
            )
        except NoRouteAvailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"request_id": req.request_id, **choice.__dict__}

    @app.post("/v1/outcomes")
    def outcome(o: OutcomeIn) -> dict:
        health = state["health"].record(o.route_id, o.success, o.latency_ms)
        body: dict = {"health": health.as_dict()}
        if not o.success and o.reason_text:
            body["reason"] = state["normaliser"].normalise(o.reason_text).as_dict()
        return body

    @app.get("/v1/partners/health")
    def partners_health() -> list[dict]:
        return state["health"].snapshot()

    @app.post("/v1/reasons/normalise")
    def normalise(r: ReasonIn) -> dict:
        return state["normaliser"].normalise(r.text).as_dict()

    @app.post("/v1/admin/kill-switch")
    def kill_switch(enabled: bool) -> dict:
        state["kill_switch"] = enabled
        return {"kill_switch": enabled}

    return app


app = create_app()
