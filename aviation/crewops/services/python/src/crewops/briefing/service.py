"""briefing-service flow: draft, grounding check, one regeneration, template fallback, save, publish."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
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
PLAN_KEEP = timedelta(hours=8)  # one shift


def _time(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at


class FactCollector:
    """Keeps the latest structured inputs from the bus so a briefing can be written on request.

    "Now" is the time of the newest risk run (else of the newest weather, else the wall clock), because a replayed
    day has its own date. Messages may arrive in any order when a replica reads the topics from the start, so an
    older one never replaces a newer one. Plans carry the time they were made at, and stay for one shift."""

    def __init__(self, max_notams: int = 50, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.risk: dict[str, Any] | None = None
        self.plans: dict[str, dict[str, Any]] = {}
        self.notams: dict[str, dict[str, Any]] = {}
        self.weather: dict[str, dict[str, Any]] = {}
        self.max_notams = max_notams
        self.clock = clock
        self._lock = threading.Lock()  # two consumers write while a briefing reads

    def handle(self, topic: str, event: dict[str, Any]) -> None:
        with self._lock:
            if topic == "risk.items.v1":
                if self.risk is None or _time(event["occurred_at"]) >= _time(self.risk["occurred_at"]):
                    self.risk = event
            elif topic == "recovery.options.v1":
                self._newest(self.plans, event["scenario_id"], event, "occurred_at")
            elif topic == "notam.parsed.v1":
                self.notams[event["notam_id"]] = event
                while len(self.notams) > self.max_notams:
                    del self.notams[min(self.notams, key=lambda k: _time(self.notams[k]["closure_end"]))]
            elif topic == "wx.observation.v1":
                self._newest(self.weather, event["station"], event, "observed_at")

    @staticmethod
    def _newest(kept: dict[str, dict[str, Any]], key: str, event: dict[str, Any], field: str) -> None:
        if key not in kept or _time(event[field]) >= _time(kept[key][field]):
            kept[key] = event

    def subscribe(self, bus: Any) -> None:
        for topic in INPUT_TOPICS:
            bus.subscribe(topic, lambda event, t=topic: self.handle(t, event))

    def _now(self) -> datetime:
        if self.risk is not None:
            return _time(self.risk["occurred_at"])
        return max((_time(w["observed_at"]) for w in self.weather.values()), default=self.clock())

    def now(self) -> datetime:
        with self._lock:
            return self._now()

    def facts(self, shift_id: str) -> FactSheet:
        """The facts that still hold: no NOTAM that has ended, no plan older than a shift."""
        with self._lock:
            now, oldest = self._now(), self.clock() - PLAN_KEEP
            plans = [p for _, p in sorted(self.plans.items()) if _time(p["occurred_at"]) > oldest]
            notams = [n for n in self.notams.values() if _time(n["closure_end"]) > now]
            return FactSheet.build(shift_id, self.risk, plans, notams, list(self.weather.values()), now)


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
        While the LLM circuit is open no second draft is asked for: the template answers at once. The same holds
        before the first risk run, because no check would catch a model that turns "unknown" into "no risk"."""
        rejected: list[str] = []
        attempts = 0
        text: str | None = None
        if facts.risk_threshold is None:
            rejected.append("no risk run seen yet")
        for _ in range(0 if facts.risk_threshold is None else self.drafts):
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
