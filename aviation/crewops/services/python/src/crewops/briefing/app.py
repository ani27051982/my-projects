"""briefing-service: shift briefings from the structured events on the bus.

- Kafka (KAFKA_BOOTSTRAP set): consumes risk.items.v1, recovery.options.v1, notam.parsed.v1 and wx.observation.v1
  in group `briefing-service` into the fact collector. A new risk run, plan or parsed NOTAM schedules a briefing
  for the current shift; the schedule is debounced (BRIEFING_DEBOUNCE_S quiet, BRIEFING_MAX_WAIT_S at most), so a
  burst gives one new version, published on briefing.ready.v1. Weather only updates the facts.
- HTTP: POST /briefings writes one now (from the collected facts or a given fact sheet); GET lists and reads them.

Shifts are three UTC bands per day, named <BRIEFING_SHIFT_PREFIX>-<yyyymmdd>-<AM|PM|NT>: AM 06-14, PM 14-22 and
NT 22-06 (a night shift keeps the date it started on).
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from crewops.briefing.facts import FactSheet
from crewops.briefing.service import INPUT_TOPICS, BriefingService, FactCollector
from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.consumers import (
    ConsumeFn,
    ConsumerRunner,
    Debouncer,
    consumer_lifespan,
    group_id,
    kafka_consumers,
    runners_ready,
)
from crewops.common.web import base_app

log = logging.getLogger(__name__)
TRIGGER_TOPICS = ("risk.items.v1", "recovery.options.v1", "notam.parsed.v1")


def shift_of(now: datetime, prefix: str = "ops") -> str:
    """The shift a moment falls in: AM 06-14Z, PM 14-22Z, NT 22-06Z (dated by the evening it started)."""
    now = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    if 6 <= now.hour < 14:
        band, day = "AM", now
    elif 14 <= now.hour < 22:
        band, day = "PM", now
    else:
        band, day = "NT", now if now.hour >= 22 else now - timedelta(days=1)
    return f"{prefix}-{day:%Y%m%d}-{band}"


class BriefingConsumer:
    """Feeds the fact collector from the bus and writes one briefing per shift after a burst of new facts."""

    def __init__(
        self,
        service: BriefingService,
        collector: FactCollector,
        quiet_s: float = 30.0,
        max_wait_s: float = 120.0,
        prefix: str = "ops",
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.service, self.collector = service, collector
        self.prefix, self.clock = prefix, clock
        self.debouncer = Debouncer("briefing", self.write, quiet_s, max_wait_s, metrics=service.metrics)
        self.last: dict[str, Any] | None = None

    def handle(self, topic: str, event: dict[str, Any]) -> None:
        if topic not in INPUT_TOPICS:
            raise ValueError(f"briefing-service does not consume {topic}")
        self.collector.handle(topic, event)
        if topic in TRIGGER_TOPICS:
            self.debouncer.offer(shift_of(self.clock(), self.prefix), topic)

    def write(self, shift_id: str, _trigger: Any) -> dict[str, Any]:
        saved = self.service.create(self.collector.facts(shift_id), "dispatcher")
        self.last = {"shift_id": shift_id, "briefing_id": saved["briefing_id"], "version": saved["version"]}
        log.info("briefing %s v%s written for %s", saved["briefing_id"], saved["version"], shift_id)
        return saved


class BriefingRequest(BaseModel):
    shift_id: str = Field(min_length=1)
    audience: str = Field(default="dispatcher", pattern="^(crew|dispatcher)$")
    facts: FactSheet | None = Field(default=None, description="Optional fact sheet; else the latest facts from the bus")


def create_app(
    service: BriefingService,
    collector: FactCollector | None = None,
    consumer: BriefingConsumer | None = None,
    consumers: list[ConsumerRunner] | None = None,
) -> FastAPI:
    collector = consumer.collector if consumer is not None else collector or FactCollector()
    runners = consumers or []
    lifespan = consumer_lifespan(
        runners,
        on_start=consumer.debouncer.start if consumer else None,
        on_stop=consumer.debouncer.stop if consumer else None,
    )
    app = base_app(
        "briefing-service",
        service.metrics,
        ready=lambda: runners_ready(runners),
        breakers=lambda: service.writer.breakers,
        lifespan=lifespan,
    )
    app.state.service, app.state.collector, app.state.consumers = service, collector, runners

    @app.get("/briefings/consumer")
    def consumer_state() -> dict[str, Any]:
        if consumer is None:
            raise HTTPException(404, "no bus consumer (KAFKA_BOOTSTRAP unset)")
        return {
            "last": consumer.last,
            "debounce": consumer.debouncer.status(),
            "current_shift": shift_of(consumer.clock(), consumer.prefix),
            "consumers": [r.status() for r in runners],
        }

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


def build_consumer(
    service: BriefingService, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> tuple[BriefingConsumer, list[ConsumerRunner]]:
    env = dict(os.environ) if env is None else env
    consumer = BriefingConsumer(
        service,
        FactCollector(),
        float(env.get("BRIEFING_DEBOUNCE_S", "30")),
        float(env.get("BRIEFING_MAX_WAIT_S", "120")),
        env.get("BRIEFING_SHIFT_PREFIX", "ops"),
    )
    runners = kafka_consumers(
        "briefing-service",
        [("facts", group_id("briefing-service", env), list(INPUT_TOPICS), consumer.handle, {})],
        service.metrics,
        env,
        consume,
    )
    return consumer, runners


def build_default() -> FastAPI:  # pragma: no cover - needs MongoDB; crewops serve briefing
    from crewops.common.bus import bus_from_env

    service = build_service(bus=bus_from_env())
    consumer, runners = build_consumer(service)
    return create_app(service, consumer=consumer if runners else None, consumers=runners)
