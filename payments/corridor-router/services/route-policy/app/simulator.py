# Author: Animesh Kumar Dubey
"""A NumPy simulator of cross-border payout corridors and partners.

It stands in for real partners so the policy can be trained and evaluated
offline. Each route has a hidden success curve that depends on amount, time
of day, weekday and purpose, so no single static rule is best everywhere.
Partners also have bad spells, which a health score shows with some noise.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.catalog import CORRIDORS, MERCHANT_TIERS, PURPOSES
from app.features import Context, Route
from app.rewards import reward

ROUTES: dict[str, Route] = {
    "atlas-swift": Route("atlas-swift", "atlas-bank", "SWIFT_GPI", 30.0, 12.0, 30.0),
    "harbor-swift": Route("harbor-swift", "harbor-fx", "SWIFT_GPI", 18.0, 6.0, 36.0),
    "summit-sepa": Route("summit-sepa", "summit-rails", "SEPA_INST", 12.0, 3.0, 2.0),
    "meridian-rtp": Route("meridian-rtp", "meridian-pay", "LOCAL_RTP", 15.0, 2.0, 1.0),
    "orbit-wallet": Route("orbit-wallet", "orbit-wallet", "WALLET", 25.0, 1.0, 0.5),
}

CORRIDOR_ROUTES: dict[str, tuple[str, ...]] = {
    "INR-EUR": ("atlas-swift", "harbor-swift", "summit-sepa"),
    "INR-USD": ("atlas-swift", "harbor-swift", "orbit-wallet"),
    "INR-GBP": ("atlas-swift", "harbor-swift", "meridian-rtp"),
    "INR-AED": ("atlas-swift", "harbor-swift", "meridian-rtp", "orbit-wallet"),
    "INR-SGD": ("atlas-swift", "harbor-swift", "meridian-rtp", "orbit-wallet"),
}

# How often a partner has a bad spell, how far its success can fall in one, and what the health
# monitor then shows: an average near 90% for a partner that works, never exact.
BAD_SPELL_SHARE = 0.35
WORST_STRENGTH = 0.4
USUAL_SUCCESS = 0.9
HEALTH_NOISE = 0.06
LOWEST_HEALTH = 0.5  # below this a route is down and is not offered

# Spread charged on the FX conversion, in basis points, by route.
SPREAD_BPS = {
    "atlas-swift": 25.0,
    "harbor-swift": 45.0,
    "summit-sepa": 35.0,
    "meridian-rtp": 30.0,
    "orbit-wallet": 55.0,
}

FAILURE_REASONS = {
    "atlas-swift": ("Beneficiary account closed", "AC04: account closed per beneficiary bank"),
    "harbor-swift": ("TIMEOUT waiting for correspondent ack", "Correspondent rejected: wrong IBAN"),
    "summit-sepa": ("Amount exceeds instant payment limit", "IBAN invalid - check digits"),
    "meridian-rtp": ("Scheme unavailable, try later", "Account number does not exist"),
    "orbit-wallet": ("Wallet KYC limit reached", "Merchant category not permitted for wallet"),
}


@dataclass(frozen=True)
class Outcome:
    success: bool
    cost_bps: float
    hours: float
    reason_raw: str | None
    reward: float


def fx_spread_bps(ctx: Context, route: Route) -> float:
    """Mean FX spread for a payout on a route. The price list never shows this.

    Spreads widen at night, before European markets open for EUR and GBP, on
    weekends for the thinner AED and SGD markets, and narrow for large amounts.
    """
    spread = SPREAD_BPS.get(route.route_id, 40.0)
    if ctx.hour < 6 or ctx.hour >= 22:
        spread += 10.0
    if ctx.corridor in ("INR-EUR", "INR-GBP") and 6 <= ctx.hour < 9:
        spread += 12.0
    if ctx.corridor in ("INR-AED", "INR-SGD") and not ctx.weekday:
        spread += 8.0 if route.rail == "SWIFT_GPI" else 14.0
    if ctx.amount > 20_000:
        spread -= 6.0
    return spread


def quoted_cost_bps(ctx: Context, route: Route) -> float:
    """What the price list says before the FX spread: what a static rule can see."""
    return route.fee_bps + route.fixed_fee / max(ctx.amount, 1.0) * 1e4


def rules_choice(ctx: Context, routes: list[Route]) -> int:
    """The static rule most payment teams start with: cheapest quoted price."""
    return int(np.argmin([quoted_cost_bps(ctx, r) for r in routes]))


class CorridorSimulator:
    """Generates contexts and realistic outcomes for any route."""

    def __init__(self, seed: int = 7, degraded_partner: str | None = None) -> None:
        self.rng = np.random.default_rng(seed)
        self.degraded_partner = degraded_partner

    def sample_context(self) -> Context:
        rng = self.rng
        corridor = CORRIDORS[rng.integers(len(CORRIDORS))]
        amount = float(np.round(np.exp(rng.normal(6.8, 1.3)), 2))  # median about 900
        return Context(
            corridor=corridor,
            amount=min(max(amount, 10.0), 250_000.0),
            hour=int(rng.integers(24)),
            weekday=bool(rng.random() < 5 / 7),
            purpose=PURPOSES[rng.choice(len(PURPOSES), p=[0.35, 0.25, 0.2, 0.1, 0.1])],
            merchant_tier=MERCHANT_TIERS[rng.choice(len(MERCHANT_TIERS), p=[0.7, 0.2, 0.1])],
        )

    @staticmethod
    def candidates(ctx: Context) -> list[Route]:
        return [ROUTES[r] for r in CORRIDOR_ROUTES[ctx.corridor]]

    def partner_state(self) -> tuple[float, float]:
        """How strong a partner is right now (1 is normal) and the health score that shows it."""
        strength = 1.0
        if self.rng.random() < BAD_SPELL_SHARE:
            strength = float(self.rng.uniform(WORST_STRENGTH, 1.0))
        seen = USUAL_SUCCESS * strength + float(self.rng.normal(0, HEALTH_NOISE))
        return strength, round(min(max(seen, LOWEST_HEALTH), 1.0), 4)

    def success_probability(self, ctx: Context, route: Route, strength: float = 1.0) -> float:
        large = ctx.amount > 5_000
        night = ctx.hour < 6 or ctx.hour >= 22
        logit = {
            "atlas-swift": 2.6,
            "harbor-swift": 2.2 - (1.6 if large else 0.0),
            "summit-sepa": 3.0 - (2.5 if ctx.amount > 15_000 else 0.0),
            "meridian-rtp": 2.4 - (1.5 if not ctx.weekday else 0.0) - (1.0 if night else 0.0),
            "orbit-wallet": 2.0
            - (2.2 if ctx.amount > 1_000 else 0.0)
            - (2.0 if ctx.purpose == "TRADE" else 0.0),
        }[route.route_id]
        if route.partner == self.degraded_partner:
            logit -= 2.5
        return float(strength / (1.0 + np.exp(-logit)))

    def expected_reward(self, ctx: Context, route: Route, strength: float = 1.0) -> float:
        p = self.success_probability(ctx, route, strength)
        return float(
            p * reward(1, self._mean_cost(ctx, route), self._mean_hours(ctx, route))
            + (1 - p) * reward(0, 0, 0)
        )

    def _mean_cost(self, ctx: Context, route: Route) -> float:
        return quoted_cost_bps(ctx, route) + fx_spread_bps(ctx, route)

    def sample_spread(self, ctx: Context, route: Route) -> float:
        """One observed FX spread, as a partner's settlement report would show it."""
        return max(fx_spread_bps(ctx, route) + float(self.rng.normal(0, 4)), 0.0)

    def _mean_hours(self, ctx: Context, route: Route) -> float:
        slow_weekend = route.rail == "SWIFT_GPI" and not ctx.weekday
        return route.nominal_hours * (2.0 if slow_weekend else 1.0)

    def outcome(self, ctx: Context, route: Route, strength: float = 1.0) -> Outcome:
        rng = self.rng
        success = bool(rng.random() < self.success_probability(ctx, route, strength))
        if not success:
            reason = FAILURE_REASONS[route.route_id][int(rng.integers(2))]
            return Outcome(False, 0.0, 0.0, reason, reward(0, 0, 0))
        cost = (
            quoted_cost_bps(ctx, route) + self.sample_spread(ctx, route) + float(rng.normal(0, 2))
        )
        hours = self._mean_hours(ctx, route) * float(np.exp(rng.normal(0, 0.3)))
        return Outcome(True, cost, hours, None, reward(1, cost, hours))
