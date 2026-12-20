# Author: Animesh Kumar Dubey
"""Deterministic tests for baseline ML scoring and input validation."""

import math
import sys
import types

import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from app.risk import (
    RISK_FEATURE_NAMES,
    RiskFeatures,
    RiskModelUnavailableError,
    RiskScorer,
    _load_mlflow_model,
    build_risk_pipeline,
    generate_synthetic_risk_data,
    linear_shap,
)


def test_baseline_returns_probability_band_and_explanatory_codes():
    result = RiskScorer().predict(
        RiskFeatures(
            inventory_coverage_hours=3,
            supplier_delay_hours=48,
            carrier_delay_hours=12,
            warehouse_backlog_orders=2000,
            daily_demand_units=500,
        )
    )
    assert 0 <= result["risk_probability"] <= 1
    assert result["risk_band"] in {"low", "medium", "high"}
    assert {
        "low_inventory_coverage",
        "supplier_delay",
        "carrier_delay",
        "warehouse_backlog",
    } <= set(result["reason_codes"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("inventory_coverage_hours", -1),
        ("supplier_delay_hours", float("nan")),
        ("carrier_delay_hours", float("inf")),
        ("warehouse_backlog_orders", 10_000_001),
        ("daily_demand_units", -4),
    ],
)
def test_bad_features_are_rejected(field, value):
    values = {
        "inventory_coverage_hours": 48,
        "supplier_delay_hours": 0,
        "carrier_delay_hours": 0,
        "warehouse_backlog_orders": 5,
        "daily_demand_units": 10,
    }
    values[field] = value
    with pytest.raises(ValueError):
        RiskFeatures(**values).as_vector()


FEATURES = RiskFeatures(
    inventory_coverage_hours=10,
    supplier_delay_hours=30,
    carrier_delay_hours=4,
    warehouse_backlog_orders=900,
    daily_demand_units=700,
)


def test_explanations_are_exact_linear_shap_in_log_odds():
    result = RiskScorer().predict(FEATURES)
    explanations = result["explanations"]
    assert explanations["method"] == "linear_shap"
    assert explanations["space"] == "log_odds"
    contributions = explanations["contributions"]
    assert [item["feature"] for item in contributions] != []
    assert {item["feature"] for item in contributions} == set(RISK_FEATURE_NAMES)
    magnitudes = [abs(item["contribution"]) for item in contributions]
    assert magnitudes == sorted(magnitudes, reverse=True)
    # Local accuracy: base value plus contributions is the model's log-odds.
    log_odds = explanations["base_value"] + sum(item["contribution"] for item in contributions)
    probability = 1 / (1 + math.exp(-log_odds))
    assert probability == pytest.approx(result["risk_probability"], abs=1e-4)
    assert result["model"] == "baseline-logistic-synthetic-v1"


def test_linear_shap_matches_manual_formula_with_background():
    matrix, labels = generate_synthetic_risk_data(400, seed=3)
    model = build_risk_pipeline().fit(matrix, labels)
    vector = FEATURES.as_vector()
    background = matrix[:50]
    base, contributions = linear_shap(model, vector, background)
    scaler, classifier = model.steps[0][1], model.steps[1][1]
    reference = scaler.transform(background).mean(axis=0)
    z = scaler.transform([vector])[0]
    expected = classifier.coef_[0] * (z - reference)
    assert np.allclose(contributions, expected)
    assert base == pytest.approx(classifier.intercept_[0] + classifier.coef_[0] @ reference)
    margin = classifier.decision_function(scaler.transform([vector]))[0]
    assert base + contributions.sum() == pytest.approx(margin)


def test_linear_shap_declines_other_estimators():
    class Opaque:
        def predict_proba(self, rows):
            return np.array([[0.4, 0.6]])

    assert linear_shap(Opaque(), FEATURES.as_vector()) is None
    wrong = make_pipeline(StandardScaler(), DecisionTreeClassifier()).fit([[0, 1], [1, 0]], [0, 1])
    assert linear_shap(wrong, [0.0, 1.0]) is None
    three = make_pipeline(StandardScaler(), StandardScaler(), LogisticRegression())
    assert linear_shap(three, [0.0]) is None
    multi = make_pipeline(StandardScaler(), LogisticRegression()).fit(
        [[0, 0], [1, 1], [2, 2]], [0, 1, 2]
    )
    assert linear_shap(multi, [0.0, 1.0]) is None
    result = RiskScorer(Opaque()).predict(FEATURES)
    assert result["explanations"] is None
    assert result["model"] == "custom-estimator"
    assert result["risk_probability"] == 0.6


def test_registered_model_is_loaded_lazily_once():
    loads = []
    baseline = build_risk_pipeline().fit(*generate_synthetic_risk_data(300, seed=9))

    def loader(uri):
        loads.append(uri)
        return baseline

    scorer = RiskScorer(model_uri="models:/commerce-risk-model/3", loader=loader)
    assert loads == []
    first = scorer.predict(FEATURES)
    scorer.predict(FEATURES)
    assert loads == ["models:/commerce-risk-model/3"]
    assert first["model"] == "models:/commerce-risk-model/3"
    assert first["explanations"]["method"] == "linear_shap"


def test_unloadable_registered_model_raises_a_safe_error():
    def loader(uri):
        raise OSError("artifact store s3://secret-bucket refused")

    scorer = RiskScorer(model_uri="models:/missing/1", loader=loader)
    with pytest.raises(RiskModelUnavailableError, match="unavailable") as error:
        scorer.predict(FEATURES)
    assert "secret-bucket" not in str(error.value)


def test_from_environment_switches_on_risk_model_uri(monkeypatch):
    monkeypatch.delenv("RISK_MODEL_URI", raising=False)
    assert RiskScorer.from_environment().model_name == "baseline-logistic-synthetic-v1"
    monkeypatch.setenv("RISK_MODEL_URI", "models:/commerce-risk-model/2")
    assert RiskScorer.from_environment().model_name == "models:/commerce-risk-model/2"


def test_mlflow_loader_imports_mlflow_lazily(monkeypatch):
    calls = []
    sklearn_module = types.ModuleType("mlflow.sklearn")
    sklearn_module.load_model = lambda uri: calls.append(uri) or "model"
    mlflow_module = types.ModuleType("mlflow")
    mlflow_module.sklearn = sklearn_module
    monkeypatch.setitem(sys.modules, "mlflow", mlflow_module)
    monkeypatch.setitem(sys.modules, "mlflow.sklearn", sklearn_module)
    assert _load_mlflow_model("models:/commerce-risk-model/1") == "model"
    assert calls == ["models:/commerce-risk-model/1"]
