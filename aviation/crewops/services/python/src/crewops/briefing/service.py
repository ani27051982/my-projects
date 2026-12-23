"""briefing-service flow: draft, grounding check, one regeneration, template fallback, save, publish."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import datetime
from typing import Any

from crewops.briefing.facts import FactSheet
from crewops.briefing.grounding import GroundingCheck
from crewops.briefing.store import BriefingStore
from crewops.briefing.writer import BriefingWriter
from crewops.common.bus import Bus
from crewops.common.telemetry import Metrics
from crewops.notam.llm import LlmError, LlmUnavailable

READY_TOPIC = "briefing.ready.v1"
INPUT_TOPICS = ("risk.items.v1", "recovery.options.v1", "notam.parsed.v1", "wx.observation.v1")


class FactCollector:
    """Keeps the latest structured inputs from the bus so a briefing can be written on request."""

    def __init__(self, max_notams: int = 50) -> None:
        self.risk: dict[str, Any] | None = None
        self.options: dict[str, Any] | None = None
        self.notams: dict[str, dict[str, Any]] = {}
        self.weather: dict[str, dict[str, Any]] = {}
        self.max_notams = max_notams

    def handle(self, topic: str, event: dict[str, Any]) -> None:
        if topic == "risk.items.v1":
            self.risk = event
        elif topic == "recovery.options.v1":
            self.options = event
        elif topic == "notam.parsed.v1":
            self.notams[event["notam_id"]] = event
            while len(self.notams) > self.max_notams:
                self.notams.pop(next(iter(self.notams)))
        elif topic == "wx.observation.v1":
            self.weather[event["station"]] = event

    def subscribe(self, bus: Any) -> None:
        for topic in INPUT_TOPICS:
            bus.subscribe(topic, lambda event, t=topic: self.handle(t, event))

    def facts(self, shift_id: str, now: datetime | None = None) -> FactSheet:
        return FactSheet.build(shift_id, self.risk, self.options, self.notams.values(), self.weather.values(), now)


class BriefingService:
    def __init__(
        self,
        writer: BriefingWriter,
        store: BriefingStore,
        bus: Bus | None = None,
        check: GroundingCheck | None = None,
        metrics: Metrics | None = None,
        drafts: int = 2,
    ) -> None:
        self.writer = writer
        self.store = store
        self.bus = bus
        self.check = check or GroundingCheck()
        self.metrics = metrics or Metrics("briefing-service")
        self.drafts = drafts

    def create(self, facts: FactSheet, audience: str = "dispatcher") -> dict[str, Any]:
        """A draft that fails the grounding check is regenerated once, then replaced by the template.
        While the LLM circuit is open no second draft is asked for: the template answers at once."""
        rejected: list[str] = []
        attempts = 0
        text: str | None = None
        for _ in range(self.drafts):
            attempts += 1
            try:
                draft = self.writer.draft(facts, audience)
            except LlmUnavailable as exc:
                rejected.append(f"llm: {exc}")
                self.metrics.count(READY_TOPIC, "llm_unavailable")
                break
            except LlmError as exc:
                rejected.append(f"llm: {exc}")
                continue
            result = self.check.check(draft, facts)
            if result.grounded:
                text = draft
                break
            rejected.extend(result.ungrounded)
            self.metrics.count(READY_TOPIC, "ungrounded_draft")
        fallback = text is None
        if text is None:
            text = self.writer.template(facts, audience)
        final = self.check.check(text, facts)
        saved = self.store.save(
            facts.shift_id,
            audience,
            text,
            facts.model_dump(mode="json"),
            final.grounded,
            fallback,
            list(dict.fromkeys(rejected)),
            attempts,
        )
        if self.bus is not None:
            self.bus.publish(
                READY_TOPIC,
                saved["briefing_id"],
                {
                    "briefing_id": saved["briefing_id"],
                    "shift_id": facts.shift_id,
                    "version": saved["version"],
                    "grounded": final.grounded,
                    "template_fallback": fallback,
                },
            )
        self.metrics.count(READY_TOPIC, "template" if fallback else "model")
        return saved
