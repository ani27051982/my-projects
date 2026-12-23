"""Redis read-through cache for parsed NOTAMs: notam:parsed:{sha256}.

The hash covers the normalised text, the prompt version and the model id, so a new prompt or model
never gets an old answer. The cache is never the only copy, and a Redis outage only means a miss:
calls go through a circuit breaker, so while Redis is down the cache misses at once instead of waiting
for a socket timeout on every NOTAM.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import hashlib
import json
import logging
import random
from typing import Any, Protocol

from crewops.common.resilience import guard_redis
from crewops.common.telemetry import Metrics
from crewops.notam.schema import ParsedNotam

log = logging.getLogger(__name__)
TTL_SECONDS = 7 * 24 * 3600


class RedisLike(Protocol):
    def get(self, name: str) -> Any: ...

    def set(self, name: str, value: str, ex: int | None = None) -> Any: ...


def normalise(text: str) -> str:
    return " ".join(text.upper().split())


def text_hash(text: str, prompt_version: str, model_id: str) -> str:
    return hashlib.sha256(f"{normalise(text)}\n{prompt_version}\n{model_id}".encode()).hexdigest()


class NotamCache:
    def __init__(
        self,
        redis: RedisLike | None,
        prompt_version: str,
        model_id: str,
        rng: random.Random | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self.redis = guard_redis(redis, metrics, name="redis-notam-cache")
        self.prompt_version = prompt_version
        self.model_id = model_id
        self.rng = rng or random.Random()
        self.hits = self.misses = self.errors = 0

    def key(self, text: str) -> str:
        return f"notam:parsed:{text_hash(text, self.prompt_version, self.model_id)}"

    def ttl(self) -> int:
        """Seven days plus up to 10% jitter, so keys written together do not expire together."""
        return TTL_SECONDS + int(self.rng.uniform(0, 0.1) * TTL_SECONDS)

    def get(self, text: str) -> dict[str, Any] | None:
        if self.redis is None:
            return None
        try:
            value = self.redis.get(self.key(text))
        except Exception as exc:  # noqa: BLE001 - any Redis failure is a miss, never an outage
            self.errors += 1
            log.warning("NOTAM cache read failed: %s", exc)
            return None
        if value is None:
            self.misses += 1
            return None
        self.hits += 1
        doc = json.loads(value)
        return doc.get("detail", doc)

    def put(self, text: str, parsed: ParsedNotam, station: str = "") -> None:
        if self.redis is None:
            return
        # notam.parsed.v1 fields without the event fields, plus the full answer under "detail"
        doc = {k: v for k, v in parsed.to_event(station).items()} | {"detail": parsed.to_doc()}
        try:
            self.redis.set(self.key(text), json.dumps(doc), ex=self.ttl())
        except Exception as exc:  # noqa: BLE001
            self.errors += 1
            log.warning("NOTAM cache write failed: %s", exc)
