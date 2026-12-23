# Author: Animesh Kumar Dubey
"""Partner health monitor: EWMA plus CUSUM change detection, one event at a time.

For each route we keep an exponentially weighted success rate and latency, and
a one-sided CUSUM on the failure indicator. CUSUM adds up how much each failure
rate observation exceeds the baseline plus a slack; when the sum crosses a
threshold, the route is marked degraded. A route whose smoothed success rate
falls below the down threshold is taken out of routing until it recovers.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass
class HealthConfig:
    alpha: float = 0.1  # EWMA weight of the newest observation
    baseline_failure: float = 0.1  # failure rate we expect from a healthy partner
    slack: float = 0.05  # CUSUM allowance before evidence accumulates
    threshold: float = 3.0  # CUSUM value that flags a degradation
    down_success: float = 0.5  # EWMA success below this means down
    min_observations: int = 20


@dataclass
class RouteHealth:
    route_id: str
    observations: int = 0
    success_ewma: float = 1.0
    latency_ewma_ms: float = 0.0
    cusum: float = 0.0
    state: str = "ok"

    def score(self) -> float:
        """Health in [0, 1] fed to the policy as a feature."""
        return 0.0 if self.state == "down" else round(self.success_ewma, 4)

    def as_dict(self) -> dict:
        return {
            "route_id": self.route_id,
            "state": self.state,
            "observations": self.observations,
            "success_ewma": round(self.success_ewma, 4),
            "latency_ewma_ms": round(self.latency_ewma_ms, 1),
            "cusum": round(self.cusum, 4),
        }


class HealthMonitor:
    def __init__(self, config: HealthConfig | None = None) -> None:
        self.config = config or HealthConfig()
        self._routes: dict[str, RouteHealth] = {}
        self._lock = threading.Lock()

    def record(self, route_id: str, success: bool, latency_ms: float) -> RouteHealth:
        cfg = self.config
        with self._lock:
            h = self._routes.setdefault(route_id, RouteHealth(route_id))
            h.observations += 1
            if h.observations == 1:
                h.success_ewma = 1.0 if success else 0.0
                h.latency_ewma_ms = latency_ms
            else:
                h.success_ewma += cfg.alpha * ((1.0 if success else 0.0) - h.success_ewma)
                h.latency_ewma_ms += cfg.alpha * (latency_ms - h.latency_ewma_ms)
            failure = 0.0 if success else 1.0
            h.cusum = max(0.0, h.cusum + failure - cfg.baseline_failure - cfg.slack)
            h.state = self._state(h)
            return h

    def _state(self, h: RouteHealth) -> str:
        cfg = self.config
        if h.observations < cfg.min_observations:
            return "ok"
        if h.success_ewma < cfg.down_success:
            return "down"
        if h.cusum > cfg.threshold:
            return "degraded"
        return "ok"

    def restore(self, saved: dict[str, RouteHealth]) -> None:
        """Continue from health saved elsewhere, for routes not seen here yet."""
        with self._lock:
            for route_id, health in saved.items():
                self._routes.setdefault(route_id, health)

    def get(self, route_id: str) -> RouteHealth:
        with self._lock:
            return self._routes.get(route_id, RouteHealth(route_id))

    def lookup(self, route_ids: list[str]) -> dict[str, RouteHealth]:
        return {r: self.get(r) for r in route_ids}

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [h.as_dict() for h in sorted(self._routes.values(), key=lambda r: r.route_id)]

    def reset(self, route_id: str) -> None:
        with self._lock:
            self._routes.pop(route_id, None)
