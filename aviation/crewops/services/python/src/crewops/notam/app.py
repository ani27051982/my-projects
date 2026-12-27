"""notam-service: parse NOTAMs into notam.parsed.v1, list stored NOTAMs, and work the human review queue.

- Kafka (KAFKA_BOOTSTRAP set): consumes notam.raw.v1 in group `notam-service`. While MongoDB is down (or its
  circuit open) the message is read again after a pause, not dead-lettered; an LLM outage queues the NOTAM for
  review as on the HTTP path; a malformed message goes to notam.raw.v1.dlq.
- HTTP: POST /notams/parse with the same fields, and the review endpoints below."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import math
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pymongo.errors import ConnectionFailure

from crewops.common.auth import caller
from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.consumers import (
    ConsumeFn,
    ConsumerRunner,
    consumer_lifespan,
    group_id,
    kafka_consumers,
    runners_ready,
)
from crewops.common.http_guards import PriorityRules, shedder_from_env
from crewops.common.idempotency import IdempotencyStore, respond
from crewops.common.resilience import CircuitOpenError
from crewops.common.web import base_app
from crewops.notam.service import NotamService, ReviewError

RAW_TOPIC = "notam.raw.v1"

# A confirm or correct is a person's decision and is never shed; reads go first. Off unless SHED_MAX_CONCURRENCY.
SHED_RULES = PriorityRules(critical=[("POST", r"^/notams/.+/(confirm|correct)$")], low=[("GET", r"^/")])
STORE_RETRY_AFTER_S = 5


class ParseRequest(BaseModel):
    notam_id: str = Field(min_length=1)
    station: str = Field(min_length=1)
    text: str = Field(min_length=1)


class ConfirmRequest(BaseModel):
    """`reviewer` counts only while the token check is off; otherwise the reviewer is the signed-in person."""

    reviewer: str | None = Field(default=None, min_length=1)


class CorrectRequest(ConfirmRequest):
    fields: dict[str, Any]


class ConfirmById(ConfirmRequest):
    notam_id: str = Field(min_length=1)


class CorrectById(CorrectRequest):
    notam_id: str = Field(min_length=1)


IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def create_app(
    service: NotamService, idempotency: IdempotencyStore | None = None, consumers: list[ConsumerRunner] | None = None
) -> FastAPI:
    """MongoDB is the system of record (and holds the review queue), so while it is unreachable the API answers
    503 with Retry-After at once (its breaker is open) instead of parsing into memory: a NOTAM that came from
    the bus is then redelivered, and the LLM answer already sits in the Redis cache, so the retry is cheap."""
    idempotency = idempotency or IdempotencyStore("notam-service", service.cache.redis, metrics=service.metrics)
    runners = consumers or []
    app = base_app(
        "notam-service",
        service.metrics,
        ready=lambda: runners_ready(runners),
        breakers=lambda: service.breakers,
        shedder=shedder_from_env("notam-service", 0, service.metrics),
        shed_rules=SHED_RULES,
        lifespan=consumer_lifespan(runners),
    )
    app.state.service, app.state.idempotency, app.state.consumers = service, idempotency, runners

    @app.exception_handler(CircuitOpenError)
    async def store_circuit_open(request: Request, exc: CircuitOpenError) -> JSONResponse:
        retry = max(math.ceil(exc.retry_in), 1)
        service.metrics.count("notam.store", "unavailable")
        return JSONResponse(
            {"detail": f"NOTAM store unavailable: {exc}"}, status_code=503, headers={"Retry-After": str(retry)}
        )

    @app.exception_handler(ConnectionFailure)
    async def store_down(request: Request, exc: ConnectionFailure) -> JSONResponse:
        service.metrics.count("notam.store", "unavailable")
        return JSONResponse(
            {"detail": "NOTAM store unavailable"}, status_code=503, headers={"Retry-After": str(STORE_RETRY_AFTER_S)}
        )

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

    def _review(request: Request, key: str | None, notam_id: str, body: ConfirmRequest) -> JSONResponse:
        """Confirm, or correct when the body holds `fields`; the same key covers both addresses of an action."""
        reviewer = caller(request) or body.reviewer
        if reviewer is None:
            raise HTTPException(422, "reviewer is needed while the token check is off")
        action = "correct" if isinstance(body, CorrectRequest) else "confirm"

        def run() -> dict[str, Any]:
            try:
                if isinstance(body, CorrectRequest):
                    return service.correct(notam_id, reviewer, body.fields).to_dict()
                return service.confirm(notam_id, reviewer).to_dict()
            except ReviewError as exc:
                code = 404 if "not in the review queue" in str(exc) else 409 if "already" in str(exc) else 422
                raise HTTPException(code, {"error": str(exc), "issues": exc.issues, "action": action}) from exc

        same = {"action": action, "notam_id": notam_id, "reviewer": reviewer}
        if isinstance(body, CorrectRequest):
            same["fields"] = body.fields
        return respond(idempotency, key, same, run)

    # The id holds a slash ("A1234/26"), which the gateway refuses in a path. These two take it in the body and
    # stand before the {notam_id:path} routes, which would read "review" as an id.
    @app.post("/notams/review/confirm")
    def confirm_by_id(request: Request, body: ConfirmById, idempotency_key: IdempotencyKey = None) -> JSONResponse:
        return _review(request, idempotency_key, body.notam_id, body)

    @app.post("/notams/review/correct")
    def correct_by_id(request: Request, body: CorrectById, idempotency_key: IdempotencyKey = None) -> JSONResponse:
        return _review(request, idempotency_key, body.notam_id, body)

    @app.post("/notams/{notam_id:path}/confirm")
    def confirm(
        request: Request, notam_id: str, body: ConfirmRequest, idempotency_key: IdempotencyKey = None
    ) -> JSONResponse:
        return _review(request, idempotency_key, notam_id, body)

    @app.post("/notams/{notam_id:path}/correct")
    def correct(
        request: Request, notam_id: str, body: CorrectRequest, idempotency_key: IdempotencyKey = None
    ) -> JSONResponse:
        return _review(request, idempotency_key, notam_id, body)

    return app


def build_service(settings: Settings | None = None, bus: Bus | None = None) -> NotamService:
    """Wire the service to MongoDB, Redis and the configured LLM backend from environment settings."""
    import os

    import redis
    from pymongo import MongoClient

    from crewops.common.telemetry import Metrics
    from crewops.notam.cache import NotamCache
    from crewops.notam.llm import make_backend
    from crewops.notam.store import NotamRepository, ReviewQueue, guard_stores

    settings = settings or Settings()
    timeout_ms = int(os.environ.get("MONGO_TIMEOUT_MS", "2000"))
    client: MongoClient = MongoClient(
        settings.mongo_url,
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=timeout_ms,
        socketTimeoutMS=timeout_ms * 2,
        tz_aware=True,
    )
    db = client.get_default_database(default="crewops")
    plain_repo, plain_review = NotamRepository(db), ReviewQueue(db)
    plain_repo.ensure_indexes()
    plain_review.ensure_indexes()
    metrics = Metrics("notam-service")
    repo, review = guard_stores(
        plain_repo,
        plain_review,
        metrics,
        failure_threshold=settings.breaker_failures,
        reset_timeout=settings.breaker_reset_s,
    )
    backend = make_backend(settings, metrics)
    cache = NotamCache(
        redis.Redis.from_url(settings.redis_url, socket_timeout=1),
        settings.prompt_version,
        backend.model_id,
        metrics=metrics,
    )
    return NotamService(backend, repo, review, bus=bus, cache=cache, settings=settings, metrics=metrics)


def build_consumers(
    service: NotamService, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> list[ConsumerRunner]:
    def handle(topic: str, event: dict[str, Any]) -> None:
        service.handle_raw(event)

    retry = {"retry_on": (CircuitOpenError, ConnectionFailure), "pause_s": 5.0}
    return kafka_consumers(
        "notam-service",
        [("raw", group_id("notam-service", env), [RAW_TOPIC], handle, retry)],
        service.metrics,
        env,
        consume,
    )


def build_default() -> FastAPI:  # pragma: no cover - needs MongoDB; crewops serve notam
    from crewops.common.bus import bus_from_env

    service = build_service(bus=bus_from_env())
    return create_app(service, consumers=build_consumers(service))
