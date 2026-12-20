# Author: Animesh Kumar Dubey
"""Real-model smoke tests, excluded by default (``-m "not ml"`` in pyproject.toml).

Run them with the optional stack installed:

    pip install -r requirements-dev.txt -r requirements-ml.txt \\
        --extra-index-url https://download.pytorch.org/whl/cpu
    pytest -m ml -p no:cacheprovider --no-cov

The Hugging Face tests download small models from the Hub on first run (about 90 MB for
MiniLM and 270 MB for the DistilBERT NLI model); set HF_HOME to cache them between CI runs.
A missing optional package skips its test, unless ML_TESTS_STRICT=1 (set it in CI), in which
case the import error fails the test instead.
"""

import importlib
import os

import numpy as np
import pytest

pytestmark = pytest.mark.ml


def require(module: str):
    if os.getenv("ML_TESTS_STRICT", "").strip() == "1":
        return importlib.import_module(module)
    return pytest.importorskip(module)


def test_minilm_embedding_has_384_normalized_dimensions():
    require("sentence_transformers")
    from app.providers import HuggingFaceEmbedder

    embedder = HuggingFaceEmbedder()
    vector = embedder.embed("Regional carrier hub flooded; parcel pickups suspended.")
    assert len(vector) == 384
    assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-4)
    similar = embedder.embed("Carrier depot under water, pickups stopped.")
    unrelated = embedder.embed("Quarterly marketing newsletter about spring colours.")
    assert np.dot(vector, similar) > np.dot(vector, unrelated)


def test_zero_shot_triage_labels_a_flood_event():
    require("transformers")
    from app.triage import CATEGORY_LABELS, URGENCY_LABELS, ZeroShotTriage

    triage = ZeroShotTriage()
    result = triage.classify(
        "Severe flooding has shut the regional carrier hub; all parcel pickups are halted "
        "until further notice.",
        "carrier_outage",
    )
    assert result["provider"] == "huggingface"
    assert result["model"] == "typeform/distilbert-base-uncased-mnli"
    assert result["urgency"] in URGENCY_LABELS
    assert result["category"] in CATEGORY_LABELS
    assert 0 < result["urgency_score"] <= 1 and 0 < result["category_score"] <= 1


def test_native_linear_shap_matches_the_shap_package():
    shap = require("shap")
    from app.risk import (
        RiskFeatures,
        RiskScorer,
        generate_synthetic_risk_data,
        linear_shap,
    )

    scorer = RiskScorer()
    model = scorer._model
    scaler, classifier = model.steps[0][1], model.steps[1][1]
    matrix, _ = generate_synthetic_risk_data()
    background = scaler.transform(matrix)
    explainer = shap.LinearExplainer(classifier, shap.maskers.Independent(background, 2_000))
    features = RiskFeatures(10, 30, 4, 900, 700)
    vector = features.as_vector()
    expected = explainer(scaler.transform([vector]))
    base, contributions = linear_shap(model, vector, matrix)
    assert np.allclose(contributions, expected.values[0], atol=1e-6)
    assert base == pytest.approx(float(np.ravel(expected.base_values)[0]), abs=1e-6)
    # The runtime path (scaler background, mean zero) agrees with the training background.
    explained = scorer.predict(features)["explanations"]
    by_feature = {item["feature"]: item["contribution"] for item in explained["contributions"]}
    assert np.allclose(
        [by_feature[name] for name in ("inventory_coverage_hours", "daily_demand_units")],
        [expected.values[0][0], expected.values[0][4]],
        atol=1e-5,
    )


def test_mlflow_train_register_and_serve_through_risk_model_uri(tmp_path, monkeypatch):
    require("mlflow")
    from app.risk import RiskFeatures, RiskScorer
    from app.training.train_risk import train_and_log

    monkeypatch.chdir(tmp_path)  # Artifacts land in ./mlruns next to the SQLite store.
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    tracking_uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    result = train_and_log(tracking_uri, register=True, rows=1_500)
    assert result["registered_version"] == "1"
    assert result["metrics"]["roc_auc"] > 0.9
    monkeypatch.setenv("MLFLOW_TRACKING_URI", tracking_uri)
    monkeypatch.setenv("RISK_MODEL_URI", "models:/commerce-risk-model/1")
    scorer = RiskScorer.from_environment()
    prediction = scorer.predict(RiskFeatures(3, 48, 12, 2_000, 500))
    assert prediction["model"] == "models:/commerce-risk-model/1"
    assert prediction["risk_band"] == "high"
    assert prediction["explanations"]["method"] == "linear_shap"


def test_mlflow_forecast_training_run(tmp_path, monkeypatch):
    require("mlflow")
    from app.training.train_forecast import train_and_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    result = train_and_log(f"sqlite:///{tmp_path / 'mlflow.db'}", rows=1_200)
    assert set(result["model_uris"]) == {"hours_until_stockout", "delivery_delay_hours"}
    assert result["metrics"]["delivery_delay_hours_p50_mae"] < 15
