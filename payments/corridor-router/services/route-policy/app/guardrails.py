# Author: Animesh Kumar Dubey
"""Rules that sit around the model.

The Java payout service has already removed every route that compliance does
not allow; the policy may only choose among the routes it receives. On top of
that, routes whose partner is down are removed, a kill switch sends every
decision to the static cheapest-price rule, and the model is skipped when no
trained policy is loaded. A candidate policy can run in shadow or serve a
canary share of payouts (app/rollout.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from app.features import Context, Route, encode_candidates
from app.fx import FxSpreadForecaster
from app.fx_feed import LiveSpread
from app.health import RouteHealth
from app.policy import NeuralLinearPolicy, Predictions
from app.rollout import Rollout
from app.simulator import quoted_cost_bps

RULES_VERSION = "rules-cheapest-quote"


class HealthView(Protocol):
    def lookup(self, route_ids: list[str]) -> dict[str, RouteHealth]: ...


@dataclass
class RouteChoice:
    route_id: str
    propensities: dict[str, float]
    predictions: dict[str, dict[str, float]]
    policy_version: str
    mode: str
    explored: bool
    dropped: list[dict[str, str]] = field(default_factory=list)
    fx_forecast: dict[str, dict[str, float]] = field(default_factory=dict)
    shadow: dict | None = None
    inputs: dict = field(default_factory=dict)  # stored with the decision, for training


class NoRouteAvailable(Exception):
    """Every allowed route was excluded or is down."""


def cheapest(ctx: Context, routes: list[Route]) -> int:
    return int(np.argmin([quoted_cost_bps(ctx, r) for r in routes]))


def choose_route(
    ctx: Context,
    candidates: list[Route],
    request_id: str,
    policy: NeuralLinearPolicy | None,
    health: HealthView,
    kill_switch: bool = False,
    exclude: frozenset[str] = frozenset(),
    forecaster: FxSpreadForecaster | None = None,
    candidate: NeuralLinearPolicy | None = None,
    rollout: Rollout | None = None,
    live_spread: LiveSpread | None = None,
) -> RouteChoice:
    status = health.lookup([r.route_id for r in candidates])
    dropped: list[dict[str, str]] = []
    routes: list[Route] = []
    for r in candidates:
        if r.route_id in exclude:
            dropped.append({"route_id": r.route_id, "reason": "already tried"})
        elif status[r.route_id].state == "down":
            dropped.append({"route_id": r.route_id, "reason": "partner down"})
        else:
            routes.append(r)
    if not routes:
        raise NoRouteAvailable("no allowed route is available")

    forecasts = (forecaster or FxSpreadForecaster()).forecast(ctx, routes)
    if live_spread is not None:
        forecasts = live_spread.adjust(ctx.corridor, forecasts)
    fx_out = {k: v.as_dict() for k, v in forecasts.items()}
    scores = {r.route_id: status[r.route_id].score() for r in routes}
    inputs = {
        "hour": ctx.hour,
        "weekday": ctx.weekday,
        "health": scores,
        "spread_bps": {k: round(v.p50, 2) for k, v in forecasts.items()},
    }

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
            fx_forecast=fx_out,
            inputs=inputs,
        )

    x = encode_candidates(
        ctx,
        routes,
        scores,
        {k: v.p50 for k, v in forecasts.items()},
    )
    rollout = rollout or Rollout()
    use_candidate = candidate is not None and rollout.use_candidate(request_id)
    serving = candidate if use_candidate else policy
    decision = serving.decide(x, seed_key=request_id)
    chosen = routes[decision.index].route_id

    shadow = None
    if candidate is not None and rollout.mode == "shadow":
        shadow_decision = candidate.decide(x, seed_key=request_id)
        shadow_route = routes[shadow_decision.index].route_id
        shadow = {"route_id": shadow_route, "policy_version": candidate.version}
        rollout.record(canary=False, shadow_agreed=shadow_route == chosen)
    else:
        rollout.record(canary=use_candidate, shadow_agreed=None)

    return RouteChoice(
        route_id=chosen,
        propensities={
            r.route_id: round(float(p), 6)
            for r, p in zip(routes, decision.propensities, strict=True)
        },
        predictions=_predictions(routes, decision.predictions),
        policy_version=serving.version,
        mode="canary" if use_candidate else "bandit",
        explored=decision.explored,
        dropped=dropped,
        fx_forecast=fx_out,
        shadow=shadow,
        inputs=inputs,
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
