"""Publishes a risk run: risk.items.v1 on the bus and the Redis risk board with a pointer swap.

The board for a run is written first and the risk:latest pointer second, so a reader never sees a
half-written board. Both keys live two hours with up to 10% random jitter (contracts/redis-keys.md).
A run that missed its time budget publishes nothing: the previous board stays and is reported stale.
Redis sits behind a circuit breaker: when the board cannot be written (Redis down, or the circuit open) the
event still goes out on the bus, the previous board stays, and it is reported stale until a write succeeds.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import logging
import random
from datetime import UTC, datetime
from typing import Any, Protocol

from crewops.common.bus import Bus
from crewops.common.resilience import CircuitBreaker, breakers_of, guard_redis
from crewops.common.telemetry import Metrics
from crewops.risk.engine import RiskRun

log = logging.getLogger(__name__)
TOPIC = "risk.items.v1"
LATEST = "risk:latest"
BOARD_TTL_S = 7200
BUDGET_S = 180.0


def board_key(run_id: str) -> str:
    return f"risk:board:{run_id}"


class RedisLike(Protocol):
    def set(self, name: str, value: str, ex: int | None = None, nx: bool = False) -> Any: ...

    def get(self, name: str) -> Any: ...


def jittered(ttl_s: int, rng: random.Random) -> int:
    return int(ttl_s * (1.0 + rng.uniform(0.0, 0.1)))


class RiskPublisher:
    def __init__(
        self,
        bus: Bus,
        redis: RedisLike | None = None,
        metrics: Metrics | None = None,
        ttl_s: int = BOARD_TTL_S,
        budget_s: float = BUDGET_S,
        seed: int | None = None,
    ) -> None:
        self.bus = bus
        self.metrics = metrics or Metrics("risk-engine")
        self.redis = guard_redis(redis, self.metrics, name="redis-risk-board")
        self.ttl_s = ttl_s
        self.budget_s = budget_s
        self.rng = random.Random(seed)
        self.stale = False

    def in_budget(self, run: RiskRun) -> bool:
        return run.elapsed_s <= self.budget_s

    def publish(self, run: RiskRun) -> dict[str, Any] | None:
        if not self.in_budget(run):
            self.stale = True
            self.metrics.set("board_stale", 1)
            self.metrics.count(TOPIC, "over_budget")
            return None
        payload: dict[str, Any] = {"run_id": run.run_id, "threshold": run.threshold, "items": run.items}
        if run.run_time_s is not None:  # the time the risks are for, as in the forecast
            payload["occurred_at"] = datetime.fromtimestamp(run.run_time_s, UTC).isoformat()
        # The board first: whoever hears of the run reads it at once.
        written = self._write_board(run) if self.redis is not None else True
        event = self.bus.publish(TOPIC, run.run_id, payload)
        self.stale = not written
        self.metrics.set("board_stale", 0 if written else 1)
        self.metrics.set("risk_items", len(run.items))
        self.metrics.count(TOPIC)
        return event

    def _write_board(self, run: RiskRun) -> bool:
        """Board first, pointer second; on any failure the pointer still names the previous board."""
        assert self.redis is not None
        ttl = jittered(self.ttl_s, self.rng)
        try:
            self.redis.set(board_key(run.run_id), json.dumps(run.board()), ex=ttl)
            self.redis.set(LATEST, run.run_id, ex=ttl)
        except Exception as exc:  # noqa: BLE001 - the event still goes out; the board degrades to stale
            log.warning("risk board %s not written: %s", run.run_id, exc)
            self.metrics.count(TOPIC, "board_write_failed")
            return False
        return True

    @property
    def breakers(self) -> list[CircuitBreaker]:
        return breakers_of(self.redis)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


def read_latest(redis: RedisLike) -> dict[str, Any] | None:
    """The board the risk:latest pointer names, or None."""
    run_id = _text(redis.get(LATEST))
    if run_id is None:
        return None
    body = _text(redis.get(board_key(run_id)))
    return json.loads(body) if body else None
