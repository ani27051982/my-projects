# Author: Animesh Kumar Dubey
"""Rules that sit around the model.

The Java payout service has already removed every route that compliance does
not allow; the policy may only choose among the routes it receives. On top of
that, routes whose partner is down are removed, a kill switch sends every
decision to the static cheapest-price rule, and the model is skipped when no
trained policy is loaded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from app.features import Context, Route, encode_candidates
from app.health import HealthMonitor
from app.policy import NeuralLinearPolicy, Predictions
from app.simulator import quoted_cost_bps

RULES_VERSION = "rules-cheapest-quote"


@dataclass
class RouteChoice:
    route_id: str
    propensities: dict[str, float]
    predictions: dict[str, dict[str, float]]
    policy_version: str
    mode: str
    explored: bool
    dropped: list[dict[str, str]] = field(default_factory=list)


class NoRouteAvailable(Exception):
    """Every allowed route was excluded or is down."""


def cheapest(ctx: Context, routes: list[Route]) -> int:
    return int(np.argmin([quoted_cost_bps(ctx, r) for r in routes]))


def choose_route(
    ctx: Context,
    candidates: list[Route],
    request_id: str,
    policy: NeuralLinearPolicy | None,
    health: HealthMonitor,
    kill_switch: bool = False,
    exclude: frozenset[str] = frozenset(),
) -> RouteChoice:
    dropped: list[dict[str, str]] = []
    routes: list[Route] = []
    for r in candidates:
        if r.route_id in exclude:
            dropped.append({"route_id": r.route_id, "reason": "already tried"})
        elif health.get(r.route_id).state == "down":
            dropped.append({"route_id": r.route_id, "reason": "partner down"})
        else:
            routes.append(r)
    if not routes:
        raise NoRouteAvailable("no allowed route is available")

    if kill_switch or policy is None:
        idx = cheapest(ctx, routes)
        return RouteChoice(
            route_id=routes[idx].route_id,
            propensities={r.route_id: float(i == idx) for i, r in enumerate(routes)},
            predictions={},
            policy_version=RULES_VERSION,
            mode="kill-switch" if kill_switch else "rules-no-model",
            explored=False,
            dropped=dropped,
        )

    scores = {r.route_id: health.get(r.route_id).score() for r in routes}
    x = encode_candidates(ctx, routes, scores)
    decision = policy.decide(x, seed_key=request_id)
    return RouteChoice(
        route_id=routes[decision.index].route_id,
        propensities={
            r.route_id: round(float(p), 6)
            for r, p in zip(routes, decision.propensities, strict=True)
        },
        predictions=_predictions(routes, decision.predictions),
        policy_version=policy.version,
        mode="bandit",
        explored=decision.explored,
        dropped=dropped,
    )


def _predictions(routes: list[Route], preds: Predictions) -> dict[str, dict[str, float]]:
    expected = preds.expected_reward()
    return {
        r.route_id: {
            "p_success": round(float(preds.p_success[i]), 4),
            "cost_bps": round(float(preds.cost_bps[i]), 2),
            "hours": round(float(preds.hours[i]), 2),
            "expected_reward": round(float(expected[i]), 4),
        }
        for i, r in enumerate(routes)
    }
