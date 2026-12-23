"""SolveWorker: recovery.requested.v1 in, recovery.options.v1 out.

One solve per cluster at a time: the worker takes lock:solve:{clusterId} with a random token
(SET NX, 90 seconds) and releases it only if the token is still its own. A request it has already
answered (same scenario and roster version) is skipped, so a redelivered message does nothing.
The whole solve, compile included, stays inside the request's deadline_s.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

import pandas as pd

from crewops.common import contracts
from crewops.common.bus import Bus
from crewops.common.telemetry import Metrics
from crewops.risk.engine import RiskEngine
from crewops.solver.compiler import RuleCompiler
from crewops.solver.ranker import PlanRanker, RankResult

IN_TOPIC = "recovery.requested.v1"
OUT_TOPIC = "recovery.options.v1"
LOCK_TTL_S = 90
IDEM_TTL_S = 24 * 3600
SAFETY_S = 0.25
RELEASE_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


def lock_key(cluster_id: str) -> str:
    return f"lock:solve:{cluster_id}"


def idem_key(scenario_id: str, roster_version: int) -> str:
    return f"idem:recovery-solver:{scenario_id}:{roster_version}"


@dataclass
class SolveContext:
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
    """Serves one simulated (or loaded) day; production reads PostgreSQL and the crew:duty cache instead."""

    engine: RiskEngine
    forecast: dict[str, Any] | pd.DataFrame
    day: date
    run_id: str = "run"
    now_s: float | None = None
    run_time_s: float | None = None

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
    def __init__(self, provider: RosterProvider, bus: Bus, redis: Any = None, metrics: Metrics | None = None,
                 max_plans: int = 3, workers: int = 8, allow_cancel: bool = True, paths: int | None = None) -> None:
        self.provider = provider
        self.bus = bus
        self.redis = redis
        self.metrics = metrics or Metrics("recovery-solver")
        self.max_plans = max_plans
        self.workers = workers
        self.allow_cancel = allow_cancel
        self.paths = paths
        self.done: set[str] = set()
        self.last: SolveStats | None = None
        self.last_result: RankResult | None = None

    # Redis helpers --------------------------------------------------------------------------------
    def _seen(self, key: str) -> bool:
        if key in self.done:
            return True
        return self.redis is not None and self.redis.get(key) is not None

    def _acquire(self, cluster_id: str, token: str) -> bool:
        if self.redis is None:
            return True
        return bool(self.redis.set(lock_key(cluster_id), token, nx=True, ex=LOCK_TTL_S))

    def _release(self, cluster_id: str, token: str) -> None:
        if self.redis is not None:
            self.redis.eval(RELEASE_LUA, 1, lock_key(cluster_id), token)

    # Handling -------------------------------------------------------------------------------------
    def handle(self, event: dict[str, Any]) -> dict[str, Any] | None:
        contracts.validate(IN_TOPIC, event)
        key = idem_key(event["scenario_id"], int(event["roster_version"]))
        if self._seen(key):
            self.metrics.count(IN_TOPIC, "duplicate")
            return None
        token = uuid.uuid4().hex
        if not self._acquire(event["cluster_id"], token):
            self.metrics.count(IN_TOPIC, "locked")
            return None
        try:
            payload = self.solve(event)
            out = self.bus.publish(OUT_TOPIC, event["scenario_id"], payload)
            self.done.add(key)
            if self.redis is not None:
                self.redis.set(key, out["event_id"], ex=IDEM_TTL_S)
            self.metrics.count(IN_TOPIC, payload["status"].lower())
            return out
        finally:
            self._release(event["cluster_id"], token)

    def solve(self, event: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        deadline = float(event["deadline_s"])
        ctx = self.provider.context(event)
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
            ranker = PlanRanker(compiled, compiler, event["scenario_id"], self.max_plans, self.allow_cancel,
                                self.workers)
            result = ranker.rank(left)
            stats.model = result.stats.get("model", {})
        stats.solve_seconds = result.solve_seconds
        stats.total_seconds = time.perf_counter() - started
        stats.status = result.status
        self.last, self.last_result = stats, result
        self.metrics.observe("solve", stats.total_seconds)
        return {"scenario_id": event["scenario_id"], "status": result.status,
                "proven_optimal": result.proven_optimal, "solve_seconds": round(stats.total_seconds, 3),
                "binding_rules": result.binding_rules, "options": [p.to_option() for p in result.plans]}
