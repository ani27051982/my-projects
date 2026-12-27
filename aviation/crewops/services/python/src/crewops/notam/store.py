"""MongoDB storage for NOTAMs: the parsed store (`notams`), the human review queue (`notam_review`)
and the LLM call log (`llm_calls`, kept 30 days by a TTL index). Classes take a pymongo Database.

`guard_stores` puts both behind one circuit breaker: while MongoDB is unreachable every store call fails at once
with CircuitOpenError instead of waiting for server selection, and notam-service answers 503 with Retry-After."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import ConnectionFailure

from crewops.common.resilience import CircuitBreaker, GuardedClient
from crewops.common.telemetry import Metrics

STATUSES = ("ACCEPTED", "REVIEW", "CONFIRMED", "CORRECTED")
CALL_TTL_SECONDS = 30 * 24 * 3600
CLAIM_S = 60  # longer than a decision takes, the wait for the broker (up to 11 s) included


def _now() -> datetime:
    return datetime.now(UTC)


def _clean(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if doc is None:
        return None
    out = dict(doc)
    out.pop("_id", None)
    for key, value in out.items():
        if isinstance(value, datetime):
            out[key] = value.replace(tzinfo=UTC).isoformat() if value.tzinfo is None else value.isoformat()
    return out


class NotamRepository:
    def __init__(self, db: Database) -> None:
        self.notams = db["notams"]
        self.calls = db["llm_calls"]

    def ensure_indexes(self) -> None:
        self.notams.create_index([("notam_id", ASCENDING)], unique=True, name="notam_id_unique")
        self.notams.create_index([("airport", ASCENDING), ("valid_from", ASCENDING)], name="airport_valid_from")
        self.notams.create_index([("status", ASCENDING)], name="status")
        self.calls.create_index([("at", ASCENDING)], expireAfterSeconds=CALL_TTL_SECONDS, name="ttl_30_days")

    def save(
        self,
        notam_id: str,
        station: str,
        text: str,
        status: str,
        parsed: dict[str, Any] | None,
        issues: list[str],
        confirmed_by: str | None = None,
    ) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status}")
        fields: dict[str, Any] = {
            "station": station,
            "text": text,
            "status": status,
            "parsed": parsed,
            "issues": issues,
            "confirmed_by": confirmed_by,
            "updated_at": _now(),
            "airport": parsed["airport"] if parsed else None,
            "valid_from": parsed["start"] if parsed else None,
        }
        self.notams.update_one(
            {"notam_id": notam_id}, {"$set": fields, "$setOnInsert": {"created_at": _now()}}, upsert=True
        )

    def get(self, notam_id: str) -> dict[str, Any] | None:
        return _clean(self.notams.find_one({"notam_id": notam_id}))

    def list(self, icao: str | None = None, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        query: dict[str, Any] = {}
        if icao:
            query["airport"] = icao
        if status:
            query["status"] = status
        cursor = self.notams.find(query).sort("valid_from", ASCENDING).limit(limit)
        return [d for d in map(_clean, cursor) if d is not None]

    def log_call(self, prompt_version: str, model: str, ok: bool, seconds: float, error: str | None = None) -> None:
        self.calls.insert_one(
            {
                "at": _now(),
                "prompt_version": prompt_version,
                "model": model,
                "ok": ok,
                "seconds": round(seconds, 4),
                "error": error,
            }
        )


class ReviewQueue:
    """NOTAMs waiting for a person: unsure, failed a check, or the model gave no answer."""

    def __init__(self, db: Database) -> None:
        self.items = db["notam_review"]

    def ensure_indexes(self) -> None:
        self.items.create_index([("notam_id", ASCENDING)], unique=True, name="notam_id_unique")
        self.items.create_index([("status", ASCENDING), ("created_at", DESCENDING)], name="status_created")

    def enqueue(
        self, notam_id: str, station: str, text: str, proposal: dict[str, Any] | None, reasons: list[str]
    ) -> None:
        self.items.update_one(
            {"notam_id": notam_id},
            {
                "$set": {
                    "station": station,
                    "text": text,
                    "proposal": proposal,
                    "reasons": reasons,
                    "status": "OPEN",
                    "resolution": None,
                    "updated_at": _now(),
                },
                "$setOnInsert": {"created_at": _now()},
            },
            upsert=True,
        )

    def get(self, notam_id: str) -> dict[str, Any] | None:
        return _clean(self.items.find_one({"notam_id": notam_id}))

    def list(self, status: str = "OPEN", limit: int = 100) -> list[dict[str, Any]]:
        cursor = self.items.find({"status": status}).sort("created_at", DESCENDING).limit(limit)
        return [d for d in map(_clean, cursor) if d is not None]

    def claim(self, notam_id: str) -> bool:
        """Takes an open item for one decision, so only one reviewer publishes it. False when someone else has it or
        it was resolved. A claim that is never given back ends after CLAIM_S."""
        now = _now()
        taken = self.items.update_one(
            {"notam_id": notam_id, "status": "OPEN", "claimed_until": {"$not": {"$gt": now}}},
            {"$set": {"claimed_until": now + timedelta(seconds=CLAIM_S)}},
        )
        return taken.matched_count == 1

    def release(self, notam_id: str) -> None:
        """Gives a claimed item back after a decision that failed."""
        self.items.update_one({"notam_id": notam_id}, {"$set": {"claimed_until": None}})

    def resolve(self, notam_id: str, reviewer: str, action: str, final: dict[str, Any]) -> None:
        self.items.update_one(
            {"notam_id": notam_id},
            {
                "$set": {
                    "status": "RESOLVED",
                    "updated_at": _now(),
                    "resolution": {"by": reviewer, "action": action, "final": final, "at": _now()},
                }
            },
        )


def guard_stores(
    repo: NotamRepository,
    review: ReviewQueue,
    metrics: Metrics | None = None,
    failure_threshold: int = 3,
    reset_timeout: float = 10.0,
) -> tuple[Any, Any]:
    """Both stores behind one breaker that counts only connection failures (not duplicate keys or bad queries)."""
    breaker = CircuitBreaker(
        "mongo-notam",
        failure_threshold=failure_threshold,
        reset_timeout=reset_timeout,
        failure_on=(ConnectionFailure,),
        metrics=metrics,
    )
    return GuardedClient(repo, breaker), GuardedClient(review, breaker)
