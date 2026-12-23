# Author: Animesh Kumar Dubey
"""Quantile forecaster for hours until stockout and expected delivery delay.

Six ``HistGradientBoostingRegressor`` models (P10/P50/P90 for each target, quantile loss) are
trained on seeded synthetic rows, like the risk baseline: the figures illustrate the method and
are not calibrated on real history. ``FORECAST_MODEL_URI`` serves a registered model that also
learned from closed cases (see training/learn.py) instead. Inputs are bounded operational
features; the forecaster never reads or changes live systems.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass

import numpy as np
from sklearn.base import BaseEstimator
from sklearn.ensemble import HistGradientBoostingRegressor

FORECAST_FEATURE_NAMES = (
    "on_hand_units",
    "daily_demand_units",
    "inbound_units",
    "inbound_eta_hours",
    "supplier_delay_hours",
    "carrier_delay_hours",
    "warehouse_backlog_orders",
    "warehouse_daily_capacity_orders",
)
QUANTILES = (0.1, 0.5, 0.9)
TARGETS = ("hours_until_stockout", "delivery_delay_hours")
HORIZON_HOURS = 720.0
MAX_DELAY_HOURS = 2_000.0
FORECAST_MODEL_NAME = "hgb-quantile-synthetic-v1"
FORECAST_SEED = 4_022_019


@dataclass(frozen=True)
class ForecastFeatures:
    """Bounded operational indicators for one SKU at one site."""

    on_hand_units: int
    daily_demand_units: int
    inbound_units: int = 0
    inbound_eta_hours: float = 0.0
    supplier_delay_hours: float = 0.0
    carrier_delay_hours: float = 0.0
    warehouse_backlog_orders: int = 0
    warehouse_daily_capacity_orders: int = 1_000

    def as_vector(self) -> list[float]:
        values = [float(value) for value in asdict(self).values()]
        if any(not np.isfinite(value) or value < 0 for value in values):
            raise ValueError("Forecast features must be finite, non-negative values")
        hours = (self.inbound_eta_hours, self.supplier_delay_hours, self.carrier_delay_hours)
        if max(hours) > 8_760:
            raise ValueError("Forecast hour features must not exceed 8760")
        if max(values) > 10_000_000:
            raise ValueError("Forecast feature exceeds the supported range")
        return values


def derive_features(matrix: np.ndarray) -> np.ndarray:
    """Add physically meaningful ratios so the trees need not learn divisions."""
    on_hand, demand, inbound, eta, supplier, carrier, backlog, capacity = matrix.T
    hourly = np.maximum(demand, 1e-6) / 24.0
    coverage = np.where(demand > 0, np.minimum(on_hand / hourly, HORIZON_HOURS), HORIZON_HOURS)
    arrival = eta + supplier
    inbound_cover = np.where(demand > 0, np.minimum(inbound / hourly, HORIZON_HOURS), 0.0)
    backlog_days = backlog / np.maximum(capacity, 1.0)
    gap = np.maximum(arrival - coverage, 0.0)
    projected = np.minimum(
        coverage + np.where(arrival <= coverage, inbound_cover, 0.0), HORIZON_HOURS
    )
    return np.column_stack([matrix, coverage, arrival, inbound_cover, backlog_days, gap, projected])


def _targets(matrix: np.ndarray, random: np.random.Generator) -> np.ndarray:
    """Synthetic ground truth with multiplicative and additive noise."""
    on_hand, demand, inbound, eta, supplier, carrier, backlog, capacity = matrix.T
    hourly = np.maximum(demand, 1e-6) / 24.0
    noise = random.lognormal(0.0, 0.18, len(matrix))
    coverage = np.where(demand > 0, on_hand / hourly * noise, HORIZON_HOURS)
    arrival = eta + supplier
    extended = np.where(arrival <= coverage, coverage + inbound / hourly * noise, coverage)
    stockout = np.clip(np.where(demand > 0, extended, HORIZON_HOURS), 0.0, HORIZON_HOURS)
    stockout_gap = np.maximum(arrival - coverage, 0.0) * (demand > 0)
    delay = (
        0.85 * carrier
        + 12.0 * backlog / np.maximum(capacity, 1.0)
        + 0.35 * np.minimum(stockout_gap, 240.0)
        + random.gamma(2.0, 1.5, len(matrix))
    )
    return np.column_stack([stockout, np.clip(delay, 0.0, MAX_DELAY_HOURS)])


def generate_synthetic_forecast_data(
    count: int = 2_000, seed: int = FORECAST_SEED
) -> tuple[np.ndarray, np.ndarray]:
    """Seeded synthetic features and targets, never real customer data."""
    random = np.random.default_rng(seed)
    demand = random.integers(0, 2_000, count).astype(float)
    demand[random.random(count) < 0.03] = 0.0
    has_inbound = random.random(count) < 0.75
    matrix = np.column_stack(
        [
            np.round(demand * random.uniform(0, 12, count)),
            demand,
            np.round(demand * random.uniform(0, 10, count)) * has_inbound,
            random.uniform(0, 336, count) * has_inbound,
            random.exponential(18, count) * (random.random(count) < 0.8),
            random.exponential(8, count) * (random.random(count) < 0.8),
            random.integers(0, 6_000, count).astype(float),
            random.integers(50, 4_000, count).astype(float),
        ]
    )
    return matrix, _targets(matrix, random)


_DEFAULT_MODELS: dict[str, dict[float, object]] = {}
_DEFAULT_LOCK = threading.Lock()


def _default_models() -> dict[str, dict[float, object]]:
    """Train the synthetic baseline once per process, on first use (about two seconds)."""
    with _DEFAULT_LOCK:
        if not _DEFAULT_MODELS:
            _DEFAULT_MODELS.update(Forecaster.train(*generate_synthetic_forecast_data()))
        return _DEFAULT_MODELS


class QuantileModels(BaseEstimator):
    """All six regressors as one estimator, so that they are registered and served together."""

    def __init__(self, models: dict[str, dict[float, object]] | None = None) -> None:
        self.models = models

    def predict(self, matrix: np.ndarray) -> np.ndarray:
        """One column per target and quantile, in the order of TARGETS and QUANTILES."""
        found = Forecaster(self.models).predict_matrix(matrix)
        return np.column_stack([found[target] for target in TARGETS])


def _load_registered(model_uri: str) -> QuantileModels:
    """Import MLflow only when a registered model is configured."""
    import mlflow.sklearn

    return mlflow.sklearn.load_model(model_uri)


class Forecaster:
    """P10/P50/P90 forecasts of hours until stockout and delivery delay hours."""

    def __init__(
        self,
        models: dict[str, dict[float, object]] | None = None,
        *,
        model_uri: str = "",
        loader: Callable[[str], QuantileModels] = _load_registered,
    ) -> None:
        self._models = models
        self._model_uri = model_uri
        self._loader = loader
        self.model_name = model_uri or FORECAST_MODEL_NAME

    @classmethod
    def from_environment(cls) -> Forecaster:
        return cls(model_uri=os.getenv("FORECAST_MODEL_URI", "").strip())

    @staticmethod
    def train(
        matrix: np.ndarray, targets: np.ndarray, sample_weight: np.ndarray | None = None
    ) -> dict[str, dict[float, object]]:
        features = derive_features(matrix)
        models: dict[str, dict[float, object]] = {}
        for column, target in enumerate(TARGETS):
            models[target] = {
                quantile: HistGradientBoostingRegressor(
                    loss="quantile",
                    quantile=quantile,
                    max_iter=60,
                    learning_rate=0.15,
                    random_state=7,
                ).fit(features, targets[:, column], sample_weight=sample_weight)
                for quantile in QUANTILES
            }
        return models

    @property
    def models(self) -> dict[str, dict[float, object]]:
        if self._models is None:
            self._models = (
                self._loader(self._model_uri).models if self._model_uri else _default_models()
            )
        return self._models

    def warm_up(self) -> None:
        """Train (or fetch) the models now so the first request is not slow."""
        _ = self.models

    def predict_matrix(self, matrix: np.ndarray) -> dict[str, np.ndarray]:
        """Quantile predictions per target, shape (rows, 3), sorted so P10 <= P50 <= P90."""
        features = derive_features(np.asarray(matrix, dtype=float))
        output: dict[str, np.ndarray] = {}
        for target, upper in zip(TARGETS, (HORIZON_HOURS, MAX_DELAY_HOURS), strict=True):
            stacked = np.column_stack(
                [self.models[target][quantile].predict(features) for quantile in QUANTILES]
            )
            output[target] = np.clip(np.sort(stacked, axis=1), 0.0, upper)
        return output

    def predict(self, features: ForecastFeatures) -> dict[str, object]:
        vector = features.as_vector()
        predictions = self.predict_matrix(np.asarray([vector]))
        stockout = predictions["hours_until_stockout"][0]
        delay = predictions["delivery_delay_hours"][0]
        if features.daily_demand_units == 0:
            stockout = np.full(len(QUANTILES), HORIZON_HOURS)  # Nothing is consumed.

        def quantiles(row: np.ndarray) -> dict[str, float]:
            return {
                f"p{int(q * 100)}": round(float(v), 2) for q, v in zip(QUANTILES, row, strict=True)
            }

        arrival = features.inbound_eta_hours + features.supplier_delay_hours
        return {
            "hours_until_stockout": quantiles(stockout),
            "delivery_delay_hours": quantiles(delay),
            "stockout_within_horizon": bool(stockout[1] < HORIZON_HOURS - 1),
            "stockout_before_inbound": bool(features.inbound_units > 0 and stockout[1] < arrival),
            "horizon_hours": HORIZON_HOURS,
            "model": self.model_name,
            "synthetic_training": not self._model_uri,
        }
