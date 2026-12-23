# Author: Animesh Kumar Dubey
"""Route health shared through Feast online features.

Each route policy replica keeps its own HealthMonitor when it runs alone. With
several replicas, the outcome worker (app/worker.py) is the one place that
updates health: it pushes features to the Feast feature server, which stores
them in Redis, and every replica reads them back from there. If the feature
server cannot answer, the replica falls back to its local monitor. After five
failures in a row it is left alone for ten seconds.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import httpx

from app.health import HealthMonitor, RouteHealth
from app.resilience import Guard, Unavailable

log = logging.getLogger("route-policy.features")

FEATURE_VIEW = "route_health"
PUSH_SOURCE = "route_health_push"
FEATURES = ("success_ewma", "cusum", "state_code", "observations", "updated_at")
STATES = ("ok", "degraded", "down")


class FeatureServerClient:
    """Talks to `feast serve` over its REST API."""

    def __init__(
        self,
        base_url: str,
        client: httpx.Client | None = None,
        guard: Guard | None = None,
        timeout: float = 0.3,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout)
        self.guard = guard or Guard("feature-server", failures=5, open_for=10, at_once=20)

    def route_health(self, route_ids: list[str]) -> dict[str, RouteHealth]:
        """Raises Unavailable when the feature server cannot answer."""
        return self.guard.call(lambda: self._route_health(route_ids))

    def push(self, health: RouteHealth, at: datetime | None = None) -> None:
        """Raises Unavailable when the feature server cannot answer."""
        self.guard.call(lambda: self._push(health, at))

    def _route_health(self, route_ids: list[str]) -> dict[str, RouteHealth]:
        body = {
            "features": [f"{FEATURE_VIEW}:{f}" for f in FEATURES],
            "entities": {"route_id": route_ids},
        }
        resp = self.client.post(f"{self.base_url}/get-online-features", json=body)
        resp.raise_for_status()
        data = resp.json()
        names = data["metadata"]["feature_names"]
        columns = {name: data["results"][i]["values"] for i, name in enumerate(names)}
        out: dict[str, RouteHealth] = {}
        for i, route_id in enumerate(route_ids):
            ewma = columns["success_ewma"][i]
            if ewma is None:  # never seen: leave it to the caller's default
                continue
            state_code = int(columns["state_code"][i] or 0)
            out[route_id] = RouteHealth(
                route_id=route_id,
                success_ewma=float(ewma),
                cusum=float(columns["cusum"][i] or 0.0),
                observations=int(columns["observations"][i] or 0),
                state=STATES[min(max(state_code, 0), 2)],
                updated_at=float(columns["updated_at"][i] or 0.0),
            )
        return out

    def _push(self, health: RouteHealth, at: datetime | None) -> None:
        ts = (at or datetime.now(UTC)).isoformat()
        body = {
            "push_source_name": PUSH_SOURCE,
            "to": "online",
            "df": {
                "route_id": [health.route_id],
                "success_ewma": [health.success_ewma],
                "cusum": [health.cusum],
                "state_code": [STATES.index(health.state)],
                "observations": [health.observations],
                "updated_at": [health.updated_at],
                "event_timestamp": [ts],
            },
        }
        resp = self.client.post(f"{self.base_url}/push", json=body)
        resp.raise_for_status()


class SharedHealth:
    """Reads health from Feast, falling back to the local monitor on any error."""

    def __init__(self, client: FeatureServerClient, local: HealthMonitor) -> None:
        self.client = client
        self.local = local

    def lookup(self, route_ids: list[str]) -> dict[str, RouteHealth]:
        try:
            shared = self.client.route_health(route_ids)
        except Unavailable as exc:
            log.warning("Feature server unavailable, using local health: %s", exc)
            return self.local.lookup(route_ids)
        return {r: shared.get(r) or self.local.get(r) for r in route_ids}
