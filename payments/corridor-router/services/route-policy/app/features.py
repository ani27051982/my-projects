# Author: Animesh Kumar Dubey
"""Feature encoding for (payout context, candidate route) pairs, in NumPy."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.catalog import CORRIDORS, MERCHANT_TIERS, PARTNERS, PURPOSES, RAILS


@dataclass(frozen=True)
class Context:
    """What we know about a payout before choosing a route.

    The amount is what the beneficiary receives, in the target currency of the corridor.
    """

    corridor: str
    amount: float
    hour: int
    weekday: bool
    purpose: str = "OTHER"
    merchant_tier: str = "STANDARD"


@dataclass(frozen=True)
class Route:
    """One allowed way to pay out: a partner on a rail with its price list."""

    route_id: str
    partner: str
    rail: str
    fee_bps: float
    fixed_fee: float
    nominal_hours: float


def _one_hot(value: str, vocab: tuple[str, ...]) -> np.ndarray:
    vec = np.zeros(len(vocab), dtype=np.float32)
    if value in vocab:
        vec[vocab.index(value)] = 1.0
    return vec


CONTEXT_DIM = len(CORRIDORS) + len(PURPOSES) + len(MERCHANT_TIERS) + 4
ROUTE_DIM = len(RAILS) + len(PARTNERS) + 4
FEATURE_DIM = CONTEXT_DIM + ROUTE_DIM + 3
DEFAULT_SPREAD_BPS = 40.0


def encode_context(ctx: Context) -> np.ndarray:
    angle = 2.0 * np.pi * (ctx.hour % 24) / 24.0
    numeric = np.array(
        [
            np.log1p(max(ctx.amount, 0.0)) / 12.0,
            np.sin(angle),
            np.cos(angle),
            1.0 if ctx.weekday else 0.0,
        ],
        dtype=np.float32,
    )
    return np.concatenate(
        [
            _one_hot(ctx.corridor, CORRIDORS),
            _one_hot(ctx.purpose, PURPOSES),
            _one_hot(ctx.merchant_tier, MERCHANT_TIERS),
            numeric,
        ]
    )


def encode_route(route: Route, health: float = 1.0) -> np.ndarray:
    numeric = np.array(
        [route.fee_bps / 100.0, route.fixed_fee / 25.0, route.nominal_hours / 48.0, health],
        dtype=np.float32,
    )
    return np.concatenate([_one_hot(route.rail, RAILS), _one_hot(route.partner, PARTNERS), numeric])


def encode_pair(
    ctx: Context, route: Route, health: float = 1.0, spread_bps: float = DEFAULT_SPREAD_BPS
) -> np.ndarray:
    """Context and route features, two interaction terms and the forecast FX spread."""
    c = encode_context(ctx)
    r = encode_route(route, health)
    log_amount = c[len(CORRIDORS) + len(PURPOSES) + len(MERCHANT_TIERS)]
    weekday = c[-1]
    interactions = np.array(
        [
            log_amount * r[len(RAILS) + len(PARTNERS) + 2],
            weekday * float(route.rail == "LOCAL_RTP"),
            spread_bps / 100.0,
        ],
        dtype=np.float32,
    )
    return np.concatenate([c, r, interactions])


def encode_candidates(
    ctx: Context,
    routes: list[Route],
    health: dict[str, float] | None = None,
    spread: dict[str, float] | None = None,
) -> np.ndarray:
    """One row per route. spread maps route_id to the forecast median FX spread."""
    health = health or {}
    spread = spread or {}
    return np.stack(
        [
            encode_pair(
                ctx, r, health.get(r.route_id, 1.0), spread.get(r.route_id, DEFAULT_SPREAD_BPS)
            )
            for r in routes
        ]
    )
