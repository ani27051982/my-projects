"""notam-service flow: cache lookup, LLM with the JSON schema, validation, save, then publish or queue."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.resilience import CircuitBreaker, breakers_of
from crewops.common.telemetry import Metrics
from crewops.notam import prompts
from crewops.notam.cache import NotamCache
from crewops.notam.llm import ChatBackend, LlmError, LlmUnavailable, complete_json
from crewops.notam.schema import ParsedNotam, llm_json_schema
from crewops.notam.store import NotamRepository, ReviewQueue
from crewops.notam.validator import NotamValidator, daily_hours

log = logging.getLogger(__name__)
PARSED_TOPIC = "notam.parsed.v1"
DECIDED = ("CONFIRMED", "CORRECTED")  # by a person


class ReviewError(ValueError):
    """A review action that cannot be applied (unknown NOTAM, or a correction that still fails a check)."""

    def __init__(self, message: str, issues: list[str] | None = None) -> None:
        super().__init__(message)
        self.issues = issues or []


class NotamParser:
    """Builds the versioned prompt and asks the backend for the NOTAM JSON."""

    def __init__(self, backend: ChatBackend, prompt_version: str = "notam-v1") -> None:
        self.backend = backend
        self.prompt_version = prompt_version
        prompts.notam_messages("", prompt_version)  # fail fast on an unknown version

    def parse(self, text: str) -> dict[str, Any]:
        return complete_json(self.backend, prompts.notam_messages(text, self.prompt_version), llm_json_schema())


@dataclass
class ParseOutcome:
    notam_id: str
    station: str
    status: str
    parsed: ParsedNotam | None
    issues: list[str] = field(default_factory=list)
    cached: bool = False
    event: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "notam_id": self.notam_id,
            "station": self.station,
            "status": self.status,
            "parsed": self.parsed.to_doc() if self.parsed else None,
            "issues": self.issues,
            "cached": self.cached,
            "event": self.event,
        }


class NotamService:
    def __init__(
        self,
        backend: ChatBackend,
        repo: NotamRepository,
        review: ReviewQueue,
        bus: Bus | None = None,
        cache: NotamCache | None = None,
        settings: Settings | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.parser = NotamParser(backend, self.settings.prompt_version)
        self.backend = backend
        self.repo = repo
        self.review = review
        self.bus = bus
        self.cache = cache or NotamCache(None, self.settings.prompt_version, backend.model_id)
        self.validator = NotamValidator(self.settings.confidence_min)
        self.metrics = metrics or Metrics("notam-service")

    @property
    def breakers(self) -> list[CircuitBreaker]:
        """The LLM breaker (remote backends only), the Redis cache breaker and the MongoDB breaker (if guarded)."""
        return breakers_of(self.backend, self.cache.redis, self.repo, self.review)

    # Parsing ------------------------------------------------------------------------------------
    def _ask(self, text: str) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            raw = self.parser.parse(text)
        except LlmError as exc:
            self.repo.log_call(
                self.parser.prompt_version, self.backend.model_id, False, time.perf_counter() - started, str(exc)
            )
            raise
        seconds = time.perf_counter() - started
        self.repo.log_call(self.parser.prompt_version, self.backend.model_id, True, seconds)
        self.metrics.observe("llm", seconds)
        return raw

    def _decided(self, notam_id: str, text: str) -> ParseOutcome | None:
        """What a person already decided about this same text. The feed repeats NOTAMs; a repeat must not undo it."""
        doc = self.repo.get(notam_id)
        if doc is None or doc["status"] not in DECIDED or doc["text"].split() != text.split():
            return None
        self.metrics.count(PARSED_TOPIC, "already_decided")
        parsed = ParsedNotam.model_validate(doc["parsed"])
        return ParseOutcome(notam_id, doc["station"], doc["status"], parsed)

    def parse(self, notam_id: str, station: str, text: str) -> ParseOutcome:
        decided = self._decided(notam_id, text)
        if decided is not None:
            return decided
        raw = self.cache.get(text)
        cached = raw is not None
        if raw is None:
            try:
                raw = self._ask(text)
            except LlmError as exc:  # never dropped: a person reads it
                if isinstance(exc, LlmUnavailable):
                    self.metrics.count(PARSED_TOPIC, "llm_unavailable")
                return self._queue(notam_id, station, text, None, [f"llm: {exc}"], False)
        result = self.validator.validate(raw, text)
        if result.parsed is not None and not cached:
            self.cache.put(text, result.parsed, station)
        if result.parsed is not None and result.parsed.notam_id != notam_id:
            result.issues.append(f"parsed notam_id {result.parsed.notam_id} differs from {notam_id}")
        if not result.ok:
            proposal = result.parsed.to_doc() if result.parsed else raw
            return self._queue(notam_id, station, text, proposal, result.issues, cached, result.parsed)
        assert result.parsed is not None
        self.repo.save(notam_id, station, text, "ACCEPTED", result.parsed.to_doc(), [])
        event = self._publish(result.parsed, station, None)
        self.metrics.count(PARSED_TOPIC, "accepted")
        return ParseOutcome(notam_id, station, "ACCEPTED", result.parsed, [], cached, event)

    def _queue(
        self,
        notam_id: str,
        station: str,
        text: str,
        proposal: dict[str, Any] | None,
        issues: list[str],
        cached: bool,
        parsed: ParsedNotam | None = None,
    ) -> ParseOutcome:
        self.review.enqueue(notam_id, station, text, proposal, issues)
        self.repo.save(notam_id, station, text, "REVIEW", parsed.to_doc() if parsed else None, issues)
        # Daily hours always need a person, so they say nothing about how sure the model is.
        self.metrics.count(PARSED_TOPIC, "review_daily_hours" if daily_hours(text) else "review")
        return ParseOutcome(notam_id, station, "REVIEW", parsed, issues, cached)

    def _publish(self, parsed: ParsedNotam, station: str, confirmed_by: str | None) -> dict[str, Any] | None:
        if self.bus is None:
            return None
        return self.bus.publish(PARSED_TOPIC, parsed.notam_id, parsed.to_event(station, confirmed_by))

    def handle_raw(self, event: dict[str, Any]) -> ParseOutcome:
        """Handler for notam.raw.v1."""
        return self.parse(event["notam_id"], event["station"], event["text"])

    # Review ------------------------------------------------------------------------------------
    def _item(self, notam_id: str) -> dict[str, Any]:
        item = self.review.get(notam_id)
        if item is None:
            raise ReviewError(f"NOTAM {notam_id} is not in the review queue")
        if item["status"] != "OPEN":
            raise ReviewError(f"NOTAM {notam_id} was already resolved")
        return item

    def confirm(self, notam_id: str, reviewer: str) -> ParseOutcome:
        """A person accepts the parser's proposal as it is."""
        item = self._item(notam_id)
        result = self.validator.schema(item["proposal"] or {})
        if result.parsed is None:
            raise ReviewError("the proposal is not a valid NOTAM; correct it instead", result.issues)
        return self._finish(item, result.parsed, reviewer, "confirm", "CONFIRMED")

    def correct(self, notam_id: str, reviewer: str, fields: dict[str, Any]) -> ParseOutcome:
        """A person fixes fields; the result must still pass every text check."""
        item = self._item(notam_id)
        merged = {**(item["proposal"] or {}), **fields, "confidence": 1.0}
        result = self.validator.validate(merged, item["text"], machine=False)
        if not result.ok:
            raise ReviewError("the correction still fails a check", result.issues)
        assert result.parsed is not None
        return self._finish(item, result.parsed, reviewer, "correct", "CORRECTED")

    def _finish(
        self, item: dict[str, Any], parsed: ParsedNotam, reviewer: str, action: str, status: str
    ) -> ParseOutcome:
        notam_id = item["notam_id"]
        if not self.review.claim(notam_id):
            raise ReviewError(f"NOTAM {notam_id} is already being resolved by another reviewer")
        # The item leaves the queue last, so after a failure in between the person can simply repeat the action.
        try:
            event = self._publish(parsed, item["station"], reviewer)
            self.repo.save(notam_id, item["station"], item["text"], status, parsed.to_doc(), [], reviewer)
            self.review.resolve(notam_id, reviewer, action, parsed.to_doc())
        except Exception:
            try:
                self.review.release(notam_id)
            except Exception as exc:  # noqa: BLE001 - the claim ends by itself
                log.warning("claim on NOTAM %s not given back: %s", notam_id, exc)
            raise
        self.metrics.count(PARSED_TOPIC, status.lower())
        return ParseOutcome(notam_id, item["station"], status, parsed, [], False, event)
