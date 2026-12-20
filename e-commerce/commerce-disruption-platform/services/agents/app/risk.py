# Author: Animesh Kumar Dubey
"""Small, explainable sklearn baseline for synthetic commerce disruption signals."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


@dataclass(frozen=True)
class RiskFeatures:
    """Numeric, bounded indicators available before an agent investigation starts."""

    inventory_coverage_hours: float
    supplier_delay_hours: float
    carrier_delay_hours: float
    warehouse_backlog_orders: int
    daily_demand_units: int

    def as_vector(self) -> list[float]:
        values = [
            self.inventory_coverage_hours,
            self.supplier_delay_hours,
            self.carrier_delay_hours,
            float(self.warehouse_backlog_orders),
            float(self.daily_demand_units),
        ]
        if any(not np.isfinite(value) or value < 0 for value in values):
            raise ValueError("Risk features must be finite, non-negative values")
        if self.inventory_coverage_hours > 8_760 or max(values[1:]) > 10_000_000:
            raise ValueError("Risk feature exceeds the supported range")
        return values


class RiskScorer:
    """Trained logistic baseline; production training must use reviewed historical labels."""

    def __init__(self, estimator=None) -> None:
        self._model = estimator or self._train_synthetic_baseline()

    def predict(self, features: RiskFeatures) -> dict[str, object]:
        vector = features.as_vector()
        probability = float(self._model.predict_proba([vector])[0][1])
        band = "high" if probability >= 0.70 else "medium" if probability >= 0.35 else "low"
        reasons = []
        if features.inventory_coverage_hours < 24:
            reasons.append("low_inventory_coverage")
        if features.supplier_delay_hours > 12:
            reasons.append("supplier_delay")
        if features.carrier_delay_hours > 6:
            reasons.append("carrier_delay")
        if features.warehouse_backlog_orders > max(100, features.daily_demand_units):
            reasons.append("warehouse_backlog")
        return {
            "risk_probability": round(probability, 4),
            "risk_band": band,
            "reason_codes": reasons,
        }

    @staticmethod
    def _train_synthetic_baseline():
        """Fit a transparent starter model on seeded synthetic rows, never real customer data."""
        random = np.random.default_rng(27151982)
        count = 1_500
        matrix = np.column_stack(
            [
                random.uniform(2, 240, count),
                random.uniform(0, 96, count),
                random.uniform(0, 72, count),
                random.integers(0, 8_000, count),
                random.integers(10, 12_000, count),
            ]
        )
        logit = (
            3.2
            - matrix[:, 0] / 38
            + matrix[:, 1] / 28
            + matrix[:, 2] / 20
            + matrix[:, 3] / 2_500
            - matrix[:, 4] / 8_000
        )
        labels = (logit + random.normal(0, 0.7, count) > 2.0).astype(int)
        model = make_pipeline(StandardScaler(), LogisticRegression(random_state=42, max_iter=500))
        return model.fit(matrix, labels)
