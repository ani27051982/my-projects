"""briefing-service HTTP API."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from crewops.briefing.facts import FactSheet
from crewops.briefing.service import BriefingService, FactCollector
from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.web import base_app


class BriefingRequest(BaseModel):
    shift_id: str = Field(min_length=1)
    audience: str = Field(default="dispatcher", pattern="^(crew|dispatcher)$")
    facts: FactSheet | None = Field(default=None, description="Optional fact sheet; else the latest facts from the bus")


def create_app(service: BriefingService, collector: FactCollector | None = None) -> FastAPI:
    collector = collector or FactCollector()
    app = base_app("briefing-service", service.metrics, breakers=lambda: service.writer.breakers)
    app.state.service, app.state.collector = service, collector

    @app.post("/briefings")
    def create(body: BriefingRequest) -> dict[str, Any]:
        facts = body.facts or collector.facts(body.shift_id)
        if facts.shift_id != body.shift_id:
            raise HTTPException(422, "facts.shift_id differs from shift_id")
        return service.create(facts, body.audience)

    @app.get("/briefings")
    def list_briefings(shift_id: str) -> list[dict[str, Any]]:
        return service.store.list(shift_id)

    @app.get("/briefings/{briefing_id}")
    def get_briefing(briefing_id: str, version: int | None = None) -> dict[str, Any]:
        doc = service.store.get(briefing_id, version)
        if doc is None:
            raise HTTPException(404, f"briefing {briefing_id} not found")
        return doc

    return app


def build_service(settings: Settings | None = None, bus: Bus | None = None) -> BriefingService:
    from pymongo import MongoClient

    from crewops.briefing.store import BriefingStore
    from crewops.briefing.writer import BriefingWriter
    from crewops.common.telemetry import Metrics
    from crewops.notam.llm import make_backend

    settings = settings or Settings()
    client: MongoClient = MongoClient(settings.mongo_url, serverSelectionTimeoutMS=5000, tz_aware=True)
    store = BriefingStore(client.get_default_database(default="crewops"))
    store.ensure_indexes()
    metrics = Metrics("briefing-service")
    return BriefingService(BriefingWriter(make_backend(settings, metrics)), store, bus=bus, metrics=metrics)


def build_default() -> FastAPI:  # pragma: no cover - needs MongoDB; crewops serve briefing
    from crewops.common.bus import bus_from_env

    return create_app(build_service(bus=bus_from_env()))
