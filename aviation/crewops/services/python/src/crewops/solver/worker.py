"""SolveWorker: recovery.requested.v1 in, recovery.options.v1 out.

One solve per cluster at a time: the worker takes lock:solve:{clusterId} with a random token
(SET NX, 90 seconds) and releases it only if the token is still its own. A request it has already
answered (same event id) is skipped, so a redelivered message does nothing, while a new request for the
same scenario and roster version is solved again. The whole solve, compile included, stays inside the
request's deadline_s.

It plans from the forecast's own time on: a leg that has left by then cannot be changed. Without a forecast, or
without its time, the answer is TIMEOUT_NO_PLAN with the binding rule NO_FORECAST and no options.

The request names the roster version to plan for. While this replica's copy of the roster is older, the solve waits
for it (ROSTER_WAIT_S, at most half of the deadline). A copy that stays behind gives TIMEOUT_NO_PLAN with the binding
rule ROSTER_BEHIND.

Redis sits behind a circuit breaker and degrades the same way everywhere: an idempotency read that fails
falls back to this process's memory, a lock that cannot be taken in Redis becomes a lock in this process
(so two solves of one cluster in this process still wait for each other), and failed writes and releases are
logged (the lock expires by itself after 90 seconds).
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

import pandas as pd

from crewops.common import contracts
from crewops.common.bus import Bus
from crewops.common.resilience import CircuitBreaker, breakers_of, guard_redis
from crewops.common.telemetry import Metrics
from crewops.data.roster_sync import RosterSync, engine_lock
from crewops.risk.engine import RiskEngine
from crewops.solver.compiler import RuleCompiler
from crewops.solver.ranker import PlanRanker, RankResult

log = logging.getLogger(__name__)
IN_TOPIC = "recovery.requested.v1"
OUT_TOPIC = "recovery.options.v1"
LOCK_TTL_S = 90
IDEM_TTL_S = 24 * 3600
SAFETY_S = 0.25
ROSTER_WAIT_S = 20.0  # how long a solve waits for roster.changed.v1 to catch up with its request
RELEASE_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


class ClusterLocked(RuntimeError):
    """Another solve holds the cluster's lock; a bus consumer reads the request again after a pause."""


class ForecastMissing(LookupError):
    """There is no forecast to plan against, or it does not say when it was made."""


def lock_key(cluster_id: str) -> str:
    return f"lock:solve:{cluster_id}"


def idem_key(event_id: str) -> str:
    return f"idem:recovery-solver:{event_id}"


def option_prefix(event: dict[str, Any]) -> str:
    """{scenario}-v{roster version}-{first 8 hex digits of the request's event id}: a second answer to the same
    scenario never reuses the option ids of the first."""
    event_id = str(event["event_id"]).lower()
    found = re.match(r"[0-9a-f]{8}", event_id)
    digits = found.group() if found else hashlib.sha256(event_id.encode()).hexdigest()[:8]
    return f"{event['scenario_id']}-v{int(event['roster_version'])}-{digits}"


@dataclass
class SolveContext:
    """`now_s` is the time to plan from (the forecast's), `run_time_s` the time its horizons are read at."""

    engine: RiskEngine
    day: date
    forecast: dict[str, Any] | pd.DataFrame
    run_id: str
    now_s: float | None = None
    run_time_s: float | None = None


class RosterProvider(Protocol):
    def context(self, request: dict[str, Any]) -> SolveContext: ...


@dataclass
class InMemoryProvider:
    """Serves one simulated (or loaded) day, planned from three hours before its first departure unless `now_s` says
    otherwise. For demos and tests; the live service reads the stored forecast instead."""

    engine: RiskEngine
    forecast: dict[str, Any] | pd.DataFrame
    day: date
    run_id: str = "run"
    now_s: float | None = None
    run_time_s: float | None = None

    def __post_init__(self) -> None:
        if self.now_s is None:
            self.now_s = float(self.engine.table(self.day).sched_dep.min()) - 3 * 3600

    def context(self, request: dict[str, Any]) -> SolveContext:
        return SolveContext(self.engine, self.day, self.forecast, self.run_id, self.now_s, self.run_time_s)


@dataclass
class SolveStats:
    scenario_id: str = ""
    crews_requested: int = 0
    crews_in_scope: int = 0
    pairings_in_scope: int = 0
    choices: int = 0
    rule_checks: int = 0
    compile_seconds: float = 0.0
    solve_seconds: float = 0.0
    total_seconds: float = 0.0
    model: dict[str, int] = field(default_factory=dict)
    status: str = ""


class SolveWorker:
    def __init__(
        self,
        provider: RosterProvider,
        bus: Bus,
        redis: Any = None,
        metrics: Metrics | None = None,
        max_plans: int = 3,
        workers: int = 8,
        allow_cancel: bool = True,
        paths: int | None = None,
    ) -> None:
        self.provider = provider
        self.roster: RosterSync | None = None  # set by the live service, whose roster follows roster.changed.v1
        self.bus = bus
        self.metrics = metrics or Metrics("recovery-solver")
        self.redis = guard_redis(redis, self.metrics, name="redis-solver")
        self._local_locks: set[str] = set()
        self._local_guard = threading.Lock()
        self.max_plans = max_plans
        self.workers = workers
        self.allow_cancel = allow_cancel
        self.paths = paths
        self.done: set[str] = set()
        self.last: SolveStats | None = None
        self.last_result: RankResult | None = None

    @property
    def breakers(self) -> list[CircuitBreaker]:
        return breakers_of(self.redis)

    # Redis helpers --------------------------------------------------------------------------------
    def _seen(self, key: str) -> bool:
        if key in self.done:
            return True
        return self.redis is not None and self.redis.safe("get", key) is not None

    def _local_acquire(self, cluster_id: str) -> bool:
        with self._local_guard:
            if cluster_id in self._local_locks:
                return False
            self._local_locks.add(cluster_id)
            return True

    def _acquire(self, cluster_id: str, token: str) -> str | None:
        """'redis' or 'local' when the lock is ours (or 'none' without Redis), None when someone else holds it."""
        if self.redis is None:
            return "none"
        try:
            return "redis" if self.redis.set(lock_key(cluster_id), token, nx=True, ex=LOCK_TTL_S) else None
        except Exception as exc:  # noqa: BLE001 - Redis down or circuit open: lock in this process instead
            log.warning("solve lock for %s taken locally, Redis unavailable: %s", cluster_id, exc)
            self.metrics.count(IN_TOPIC, "lock_degraded")
            return "local" if self._local_acquire(cluster_id) else None

    def _release(self, cluster_id: str, token: str, mode: str = "redis") -> None:
        if mode == "local":
            with self._local_guard:
                self._local_locks.discard(cluster_id)
        elif mode == "redis" and self.redis is not None:
            self.redis.safe("eval", RELEASE_LUA, 1, lock_key(cluster_id), token)

    # Handling -------------------------------------------------------------------------------------
    def handle(self, event: dict[str, Any], raise_if_locked: bool = False) -> dict[str, Any] | None:
        """recovery.options.v1 as published, or None for a duplicate or (unless raise_if_locked) a locked cluster."""
        contracts.validate(IN_TOPIC, event)
        key = idem_key(event["event_id"])
        if self._seen(key):
            self.metrics.count(IN_TOPIC, "duplicate")
            return None
        token = uuid.uuid4().hex
        mode = self._acquire(event["cluster_id"], token)
        if mode is None:
            self.metrics.count(IN_TOPIC, "locked")
            if raise_if_locked:
                raise ClusterLocked(f"cluster {event['cluster_id']} is being solved")
            return None
        try:
            payload = self.solve(event)
            out = self.bus.publish(OUT_TOPIC, event["scenario_id"], payload)
            self.done.add(key)
            if self.redis is not None:
                self.redis.safe("set", key, out["event_id"], ex=IDEM_TTL_S)
            self.metrics.count(IN_TOPIC, payload["status"].lower())
            return out
        finally:
            self._release(event["cluster_id"], token, mode)

    def solve(self, event: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        deadline = float(event["deadline_s"])
        version = int(event["roster_version"])
        if self.roster is not None and not self.roster.wait_for(version, min(ROSTER_WAIT_S, deadline / 2)):
            return self._no_plan(event, "ROSTER_BEHIND", f"the roster copy has not reached version {version}", started)
        try:
            ctx = self.provider.context(event)
            if ctx.now_s is None:
                raise ForecastMissing("the forecast does not say when it was made")
        except ForecastMissing as exc:
            return self._no_plan(event, "NO_FORECAST", str(exc), started)
        with engine_lock(ctx.engine):  # roster changes from roster.changed.v1 wait for the solve
            return self._solve(event, ctx, started, deadline)

    def _no_plan(self, event: dict[str, Any], rule: str, why: str, started: float) -> dict[str, Any]:
        log.warning("no plan for %s: %s", event["scenario_id"], why, extra={"scenario_id": event["scenario_id"]})
        self.metrics.count(IN_TOPIC, rule.lower())
        result = RankResult("TIMEOUT_NO_PLAN", False, [], 0.0, [rule])
        return self._answer(event, result, time.perf_counter() - started)

    def _solve(self, event: dict[str, Any], ctx: SolveContext, started: float, deadline: float) -> dict[str, Any]:
        engine = ctx.engine
        stats = SolveStats(event["scenario_id"], len(event["crew_ids"]))
        projected = engine.deterministic(ctx.day, ctx.forecast, ctx.run_time_s)
        paths = engine.sample(ctx.day, ctx.forecast, ctx.run_id, ctx.run_time_s, n_paths=self.paths)
        compiler = RuleCompiler(engine, ctx.day, projected, paths, now_s=ctx.now_s)
        compiled = compiler.compile(list(event["crew_ids"]))
        stats.compile_seconds = time.perf_counter() - started
        stats.crews_in_scope, stats.pairings_in_scope = len(compiled.crews), len(compiled.pairings)
        stats.choices, stats.rule_checks = len(compiled.options), compiled.checks
        left = deadline - (time.perf_counter() - started) - SAFETY_S
        if not compiled.pairings:
            result = RankResult("NO_LEGAL_PLAN", False, [], 0.0, ["NO_DUTY_TODAY"])
        elif left <= 0.05:
            result = RankResult("TIMEOUT_NO_PLAN", False, [], 0.0, [])
        else:
            ranker = PlanRanker(
                compiled, compiler, option_prefix(event), self.max_plans, self.allow_cancel, self.workers
            )
            result = ranker.rank(left)
            stats.model = result.stats.get("model", {})
        stats.solve_seconds = result.solve_seconds
        stats.total_seconds = time.perf_counter() - started
        stats.status = result.status
        self.last, self.last_result = stats, result
        self.metrics.observe("solve", stats.total_seconds)
        return self._answer(event, result, stats.total_seconds)

    @staticmethod
    def _answer(event: dict[str, Any], result: RankResult, seconds: float) -> dict[str, Any]:
        """The recovery.options.v1 payload. The version is the request's: the roster planned on is at least as new,
        and a plan made on a newer one is refused by the version check when it is applied."""
        return {
            "scenario_id": event["scenario_id"],
            "roster_version": int(event["roster_version"]),
            "status": result.status,
            "proven_optimal": result.proven_optimal,
            "solve_seconds": round(seconds, 3),
            "binding_rules": result.binding_rules,
            "options": [p.to_option() for p in result.plans],
        }
