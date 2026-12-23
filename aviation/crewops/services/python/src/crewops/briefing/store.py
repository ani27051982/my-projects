"""BriefingStore: versioned briefings in MongoDB (`briefings`, unique on briefing_id + version).

Every regeneration is a new version; old versions are kept with the fact sheet they were written from.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError


def briefing_id(shift_id: str, audience: str) -> str:
    return f"{shift_id}:{audience}"


def _clean(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if doc is None:
        return None
    out = {k: v for k, v in doc.items() if k != "_id"}
    created = out.get("created_at")
    if isinstance(created, datetime):
        out["created_at"] = (created if created.tzinfo else created.replace(tzinfo=UTC)).isoformat()
    return out


class BriefingStore:
    def __init__(self, db: Database, max_tries: int = 5) -> None:
        self.briefings = db["briefings"]
        self.max_tries = max_tries

    def ensure_indexes(self) -> None:
        self.briefings.create_index(
            [("briefing_id", ASCENDING), ("version", ASCENDING)], unique=True, name="briefing_version_unique"
        )
        self.briefings.create_index([("shift_id", ASCENDING), ("version", DESCENDING)], name="shift_version")

    def latest_version(self, bid: str) -> int:
        doc = self.briefings.find_one({"briefing_id": bid}, sort=[("version", DESCENDING)])
        return int(doc["version"]) if doc else 0

    def save(
        self,
        shift_id: str,
        audience: str,
        text: str,
        facts: dict[str, Any],
        grounded: bool,
        template_fallback: bool,
        ungrounded: list[str] | None = None,
        attempts: int = 1,
    ) -> dict[str, Any]:
        """Insert the next version; a concurrent writer that took the same number makes us try the next one."""
        bid = briefing_id(shift_id, audience)
        for _ in range(self.max_tries):
            doc = {
                "briefing_id": bid,
                "shift_id": shift_id,
                "audience": audience,
                "version": self.latest_version(bid) + 1,
                "text": text,
                "facts": facts,
                "grounded": grounded,
                "template_fallback": template_fallback,
                "ungrounded": ungrounded or [],
                "attempts": attempts,
                "created_at": datetime.now(UTC),
            }
            try:
                self.briefings.insert_one(doc)
            except DuplicateKeyError:
                continue
            out = _clean(doc)
            assert out is not None
            return out
        raise RuntimeError(f"could not save a new version of {bid} after {self.max_tries} tries")

    def get(self, bid: str, version: int | None = None) -> dict[str, Any] | None:
        if version is None:
            return _clean(self.briefings.find_one({"briefing_id": bid}, sort=[("version", DESCENDING)]))
        return _clean(self.briefings.find_one({"briefing_id": bid, "version": version}))

    def list(self, shift_id: str) -> list[dict[str, Any]]:
        cursor = self.briefings.find({"shift_id": shift_id}, {"facts": 0}).sort("version", DESCENDING)
        return [d for d in map(_clean, cursor) if d is not None]
