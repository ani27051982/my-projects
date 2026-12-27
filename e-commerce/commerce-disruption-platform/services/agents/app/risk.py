# Author: Animesh Kumar Dubey
"""Small, explainable sklearn baseline for synthetic commerce disruption signals.

Predictions carry exact SHAP explanations for the logistic pipeline, computed natively in
log-odds space (no ``shap`` package needed at runtime). A registered MLflow model can replace
the built-in baseline by setting ``RISK_MODEL_URI`` (for example
``models:/commerce-risk-model/1``); it is loaded lazily on first use.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

RISK_FEATURE_NAMES = (
    "inventory_coverage_hours",
    "supplier_delay_hours",
    "carrier_delay_hours",
    "warehouse_backlog_orders",
    "daily_demand_units",
)
BASELINE_MODEL_NAME = "baseline-logistic-synthetic-v1"
SYNTHETIC_SEED = 27151982

logger = logging.getLogger("commerce.agents.risk")


class RiskModelUnavailableError(RuntimeError):
    """The configured risk model could not be loaded."""


@dataclass(frozen=True)
class RiskFeatures:
    """Numeric, bounded indicators available before an agent investigation starts."""

    inventory_coverage_hours: float
    supplier_delay_hours: float
    carrier_delay_hours: float
    warehouse_backlog_orders: int
    daily_demand_units: int

    @classmethod
    def from_given(cls, given: dict[str, float]) -> RiskFeatures:
        """Stock coverage and demand have to be given. A delay or backlog nobody named is none."""
        none = {"supplier_delay_hours": 0.0, "carrier_delay_hours": 0.0}
        return cls(**none | {"warehouse_backlog_orders": 0} | given)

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


def generate_synthetic_risk_data(
    count: int = 1_500, seed: int = SYNTHETIC_SEED
) -> tuple[np.ndarray, np.ndarray]:
    """Seeded synthetic rows and labels, never real customer data."""
    random = np.random.default_rng(seed)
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
    return matrix, labels


def build_risk_pipeline() -> Pipeline:
    return make_pipeline(StandardScaler(), LogisticRegression(random_state=42, max_iter=500))


def linear_shap(model: Any, vector: list[float], background: np.ndarray | None = None):
    """Exact SHAP values in log-odds space for a StandardScaler + LogisticRegression pipeline.

    For a linear model with independent features, phi_i = coef_i * (z_i - E[z_i]) where z are the
    standardized features and E is over the background data; the base value is the expected
    log-odds, intercept + coef . E[z]. The background defaults to the scaler's training data,
    whose standardized mean is zero. Returns None for estimators of any other shape.
    """
    steps = getattr(model, "steps", None)
    if not steps or len(steps) != 2:
        return None
    scaler, classifier = steps[0][1], steps[1][1]
    if not isinstance(scaler, StandardScaler) or not isinstance(classifier, LogisticRegression):
        return None
    coef = np.asarray(classifier.coef_, dtype=float)
    if coef.shape[0] != 1 or coef.shape[1] != len(vector):
        return None
    coef = coef[0]
    z = scaler.transform(np.asarray([vector], dtype=float))[0]
    reference = (
        np.zeros_like(coef)
        if background is None
        else scaler.transform(np.asarray(background, dtype=float)).mean(axis=0)
    )
    contributions = coef * (z - reference)
    base_value = float(classifier.intercept_[0] + coef @ reference)
    return base_value, contributions


class RiskScorer:
    """Logistic baseline (or a registered MLflow model); production must use reviewed labels."""

    def __init__(
        self,
        estimator=None,
        *,
        model_uri: str | None = None,
        loader: Callable[[str], Any] | None = None,
    ) -> None:
        self._model_uri = (model_uri or "").strip() or None
        self._loader = loader or _load_mlflow_model
        self._lock = threading.Lock()
        if self._model_uri:
            self._model = estimator  # Loaded lazily on first prediction.
            self.model_name = self._model_uri
        else:
            self._model = estimator or self._train_synthetic_baseline()
            self.model_name = BASELINE_MODEL_NAME if estimator is None else "custom-estimator"

    @classmethod
    def from_environment(cls) -> RiskScorer:
        return cls(model_uri=os.getenv("RISK_MODEL_URI", ""))

    def _estimator(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    try:
                        self._model = self._loader(self._model_uri or "")
                    except Exception as error:
                        logger.exception("Risk model could not be loaded from RISK_MODEL_URI")
                        raise RiskModelUnavailableError("Risk model is unavailable") from error
        return self._model

    def predict(self, features: RiskFeatures) -> dict[str, object]:
        vector = features.as_vector()
        model = self._estimator()
        probability = float(model.predict_proba([vector])[0][1])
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
            "model": self.model_name,
            "explanations": self._explain(model, vector),
        }

    @staticmethod
    def _explain(model, vector: list[float]) -> dict[str, object] | None:
        shap_values = linear_shap(model, vector)
        if shap_values is None:
            return None
        base_value, contributions = shap_values
        order = sorted(range(len(vector)), key=lambda index: -abs(contributions[index]))
        return {
            "method": "linear_shap",
            "space": "log_odds",
            "base_value": round(base_value, 6),
            "contributions": [
                {
                    "feature": RISK_FEATURE_NAMES[index],
                    "value": vector[index],
                    "contribution": round(float(contributions[index]), 6),
                }
                for index in order
            ],
        }

    @staticmethod
    def _train_synthetic_baseline():
        """Fit a transparent starter model on seeded synthetic rows, never real customer data."""
        matrix, labels = generate_synthetic_risk_data()
        return build_risk_pipeline().fit(matrix, labels)


def _load_mlflow_model(model_uri: str):
    """Import MLflow only when a registered model is configured."""
    import mlflow.sklearn

    return mlflow.sklearn.load_model(model_uri)
