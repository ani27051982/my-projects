"""notam-service HTTP API: parse a NOTAM, list stored NOTAMs, and work the human review queue."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.web import base_app
from crewops.notam.service import NotamService, ReviewError


class ParseRequest(BaseModel):
    notam_id: str = Field(min_length=1)
    station: str = Field(min_length=1)
    text: str = Field(min_length=1)


class ConfirmRequest(BaseModel):
    reviewer: str = Field(min_length=1)


class CorrectRequest(BaseModel):
    reviewer: str = Field(min_length=1)
    fields: dict[str, Any]


def create_app(service: NotamService) -> FastAPI:
    app = base_app("notam-service", service.metrics, breakers=lambda: service.breakers)
    app.state.service = service

    @app.post("/notams/parse")
    def parse(body: ParseRequest) -> dict[str, Any]:
        return service.parse(body.notam_id, body.station, body.text).to_dict()

    @app.get("/notams")
    def list_notams(icao: str | None = None, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return service.repo.list(icao=icao, status=status, limit=limit)

    @app.get("/notams/review")
    def review_items(status: str = "OPEN", limit: int = 100) -> list[dict[str, Any]]:
        return service.review.list(status=status, limit=limit)

    @app.get("/notams/{notam_id:path}")
    def get_notam(notam_id: str) -> dict[str, Any]:
        doc = service.repo.get(notam_id)
        if doc is None:
            raise HTTPException(404, f"NOTAM {notam_id} not found")
        return doc

    def _review(action: str, notam_id: str, call: Any) -> dict[str, Any]:
        try:
            return call().to_dict()
        except ReviewError as exc:
            code = 404 if "not in the review queue" in str(exc) else 409 if "already" in str(exc) else 422
            raise HTTPException(code, {"error": str(exc), "issues": exc.issues, "action": action}) from exc

    @app.post("/notams/{notam_id:path}/confirm")
    def confirm(notam_id: str, body: ConfirmRequest) -> dict[str, Any]:
        return _review("confirm", notam_id, lambda: service.confirm(notam_id, body.reviewer))

    @app.post("/notams/{notam_id:path}/correct")
    def correct(notam_id: str, body: CorrectRequest) -> dict[str, Any]:
        return _review("correct", notam_id, lambda: service.correct(notam_id, body.reviewer, body.fields))

    return app


def build_service(settings: Settings | None = None, bus: Bus | None = None) -> NotamService:
    """Wire the service to MongoDB, Redis and the configured LLM backend from environment settings."""
    import redis
    from pymongo import MongoClient

    from crewops.common.telemetry import Metrics
    from crewops.notam.cache import NotamCache
    from crewops.notam.llm import make_backend
    from crewops.notam.store import NotamRepository, ReviewQueue

    settings = settings or Settings()
    client: MongoClient = MongoClient(settings.mongo_url, serverSelectionTimeoutMS=5000, tz_aware=True)
    db = client.get_default_database(default="crewops")
    repo, review = NotamRepository(db), ReviewQueue(db)
    repo.ensure_indexes()
    review.ensure_indexes()
    metrics = Metrics("notam-service")
    backend = make_backend(settings, metrics)
    cache = NotamCache(redis.Redis.from_url(settings.redis_url, socket_timeout=1), settings.prompt_version,
                       backend.model_id, metrics=metrics)
    return NotamService(backend, repo, review, bus=bus, cache=cache, settings=settings, metrics=metrics)


def build_default() -> FastAPI:  # pragma: no cover - needs MongoDB; crewops serve notam
    from crewops.common.bus import bus_from_env

    return create_app(build_service(bus=bus_from_env()))
