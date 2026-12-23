# Author: Animesh Kumar Dubey
"""The `Idempotency-Key` request header (draft-ietf-httpapi-idempotency-key-header) for POST endpoints whose
effect must happen once: a recovery solve request, a NOTAM confirm or correct.

- No header: the request runs as before (the key is optional).
- First request with a key: it runs; a 2xx answer is stored for 24 hours with a fingerprint of the request.
- Same key and same request again: the stored answer is replayed (header `Idempotent-Replayed: true`).
- Same key, different request: 422. Same key while the first is still running: 409.
- Error answers are not stored, so the client may repeat a failed request with the same key.

Answers live in this process and, when a Redis client is given, in Redis (`idem:http:{scope}:{sha256(key)}`),
so another replica replays them too. Redis sits behind its circuit breaker: when it is down the store degrades
to this process's memory instead of failing the request.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from crewops.common.resilience import guard_redis
from crewops.common.telemetry import Metrics

HEADER = "Idempotency-Key"
TTL_S = 24 * 3600


class IdempotencyError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class Stored:
    fingerprint: str
    status: int
    body: Any


def parse_key(header: str) -> str:
    """The key from the header: a Structured Fields string ("...") as the draft writes it, or a bare token."""
    value = header.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    if not 1 <= len(value) <= 255 or not value.isprintable() or '"' in value:
        raise IdempotencyError(400, f"{HEADER} must be 1 to 255 printable characters")
    return value


def fingerprint(body: Any) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


class IdempotencyStore:
    def __init__(
        self,
        scope: str,
        redis: Any = None,
        ttl_s: int = TTL_S,
        metrics: Metrics | None = None,
        clock: Callable[[], float] = time.time,
        max_entries: int = 10_000,
    ) -> None:
        self.scope = scope
        self.redis = guard_redis(redis, metrics, name=f"redis-idem-{scope}")
        self.ttl_s = ttl_s
        self.metrics = metrics
        self.clock = clock
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._memory: OrderedDict[str, tuple[float, Stored]] = OrderedDict()
        self._running: set[str] = set()
        self.replayed = 0

    def _redis_key(self, key: str) -> str:
        return f"idem:http:{self.scope}:{hashlib.sha256(key.encode()).hexdigest()}"

    def _get(self, key: str) -> Stored | None:
        with self._lock:
            hit = self._memory.get(key)
            if hit is not None:
                if hit[0] > self.clock():
                    return hit[1]
                del self._memory[key]
        if self.redis is None:
            return None
        raw = self.redis.safe("get", self._redis_key(key))
        if raw is None:
            return None
        doc = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        return Stored(doc["fingerprint"], int(doc["status"]), doc["body"])

    def _put(self, key: str, stored: Stored) -> None:
        with self._lock:
            self._memory[key] = (self.clock() + self.ttl_s, stored)
            self._memory.move_to_end(key)
            while len(self._memory) > self.max_entries:
                self._memory.popitem(last=False)
        if self.redis is not None:
            doc = {"fingerprint": stored.fingerprint, "status": stored.status, "body": stored.body}
            self.redis.safe("set", self._redis_key(key), json.dumps(doc, default=str), ex=self.ttl_s)

    def run(self, header: str | None, request: Any, fn: Callable[[], Any], status: int = 200) -> tuple[int, Any, bool]:
        """(status, body, replayed). Raises IdempotencyError for a bad, reused or busy key."""
        if header is None:
            return status, fn(), False
        key, print_ = parse_key(header), fingerprint(request)
        stored = self._get(key)
        if stored is not None:
            if stored.fingerprint != print_:
                raise IdempotencyError(422, f"{HEADER} was already used for a different request")
            self.replayed += 1
            if self.metrics is not None:
                self.metrics.count(f"idempotency.{self.scope}", "replayed")
            return stored.status, stored.body, True
        with self._lock:
            if key in self._running:
                raise IdempotencyError(409, f"a request with this {HEADER} is still being processed")
            self._running.add(key)
        try:
            body = fn()
            self._put(key, Stored(print_, status, body))
            return status, body, False
        finally:
            with self._lock:
                self._running.discard(key)


def respond(store: IdempotencyStore, header: str | None, request: Any, fn: Callable[[], Any]) -> JSONResponse:
    """Run `fn` under the store and turn the outcome into a JSON response (HTTPException for key errors)."""
    try:
        status, body, replayed = store.run(header, request, lambda: jsonable_encoder(fn()))
    except IdempotencyError as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    response = JSONResponse(body, status_code=status)
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return response
