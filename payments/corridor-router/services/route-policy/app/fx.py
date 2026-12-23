# Author: Animesh Kumar Dubey
"""FX spread forecaster built with scikit-learn.

A price list shows fees but not the FX spread a partner will charge, and the
spread moves with the hour, the weekday, the corridor and the amount. This
module learns that pattern from past settlement reports with two gradient
boosting models: one for the median spread and one for the 90th percentile.
The median is a routing feature for the bandit, and both are returned to
callers so operations can see the cost risk of a route.

Model files are produced by app/train.py. Load only files you produced:
joblib files can run code when loaded.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from app.catalog import CORRIDORS, PARTNERS, RAILS
from app.features import Context, Route

log = logging.getLogger("route-policy.fx")

# Last month's published average spread per partner: the fallback when no model is loaded.
PUBLISHED_SPREAD_BPS = {
    "atlas-bank": 28.0,
    "harbor-fx": 48.0,
    "summit-rails": 38.0,
    "meridian-pay": 33.0,
    "orbit-wallet": 58.0,
}
DEFAULT_SPREAD_BPS = 40.0


def spread_features(ctx: Context, route: Route) -> np.ndarray:
    angle = 2.0 * np.pi * (ctx.hour % 24) / 24.0
    row = np.zeros(len(CORRIDORS) + len(PARTNERS) + len(RAILS) + 4, dtype=np.float64)
    if ctx.corridor in CORRIDORS:
        row[CORRIDORS.index(ctx.corridor)] = 1.0
    offset = len(CORRIDORS)
    if route.partner in PARTNERS:
        row[offset + PARTNERS.index(route.partner)] = 1.0
    offset += len(PARTNERS)
    if route.rail in RAILS:
        row[offset + RAILS.index(route.rail)] = 1.0
    offset += len(RAILS)
    row[offset:] = [np.sin(angle), np.cos(angle), float(ctx.weekday), np.log1p(ctx.amount)]
    return row


@dataclass
class SpreadForecast:
    p50: float
    p90: float

    def as_dict(self) -> dict[str, float]:
        return {"p50_bps": round(self.p50, 2), "p90_bps": round(self.p90, 2)}


@dataclass
class FxSpreadForecaster:
    """Median and 90th-percentile spread models; None means the published table."""

    median: HistGradientBoostingRegressor | None = None
    upper: HistGradientBoostingRegressor | None = None
    version: str = "published-table"
    metrics: dict = field(default_factory=dict)

    @classmethod
    def fit(
        cls, x: np.ndarray, spread: np.ndarray, version: str, seed: int = 7
    ) -> FxSpreadForecaster:
        def model(q: float) -> HistGradientBoostingRegressor:
            return HistGradientBoostingRegressor(
                loss="quantile", quantile=q, max_iter=150, learning_rate=0.1, random_state=seed
            ).fit(x, spread)

        return cls(model(0.5), model(0.9), version)

    def predict_rows(self, pairs: list[tuple[Context, Route]]) -> list[SpreadForecast]:
        if not pairs:
            return []
        if self.median is None or self.upper is None:
            out = []
            for _, route in pairs:
                base = PUBLISHED_SPREAD_BPS.get(route.partner, DEFAULT_SPREAD_BPS)
                out.append(SpreadForecast(base, base * 1.25))
            return out
        x = np.stack([spread_features(c, r) for c, r in pairs])
        p50 = np.maximum(self.median.predict(x), 0.0)
        p90 = np.maximum(self.upper.predict(x), p50)
        return [SpreadForecast(float(a), float(b)) for a, b in zip(p50, p90, strict=True)]

    def forecast(self, ctx: Context, routes: list[Route]) -> dict[str, SpreadForecast]:
        rows = self.predict_rows([(ctx, r) for r in routes])
        return {r.route_id: f for r, f in zip(routes, rows, strict=True)}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "median": self.median,
                "upper": self.upper,
                "version": self.version,
                "metrics": self.metrics,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path) -> FxSpreadForecaster:
        data = joblib.load(path)
        return cls(data["median"], data["upper"], data["version"], data["metrics"])


def load_forecaster(path: Path | None) -> FxSpreadForecaster:
    if path is not None and path.exists():
        return FxSpreadForecaster.load(path)
    log.warning("No FX model at %s; using published average spreads", path)
    return FxSpreadForecaster()


def evaluate(
    forecaster: FxSpreadForecaster, pairs: list[tuple[Context, Route]], spread: np.ndarray
) -> dict[str, float]:
    """Error of the median forecast against the published table, and p90 coverage."""
    rows = forecaster.predict_rows(pairs)
    p50 = np.array([f.p50 for f in rows])
    p90 = np.array([f.p90 for f in rows])
    table = np.array([PUBLISHED_SPREAD_BPS.get(r.partner, DEFAULT_SPREAD_BPS) for _, r in pairs])
    return {
        "mae_bps": round(float(np.mean(np.abs(p50 - spread))), 3),
        "published_table_mae_bps": round(float(np.mean(np.abs(table - spread))), 3),
        "p90_coverage": round(float(np.mean(spread <= p90)), 3),
    }
