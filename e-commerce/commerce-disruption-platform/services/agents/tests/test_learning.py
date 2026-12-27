# Author: Animesh Kumar Dubey
"""Training for real: MLflow in a local database, SHAP, and learning from closed cases."""

import json
import os
import runpy
import sys

import numpy as np
import pytest
import shap

import app.training.learn as learning
from app.forecast import FORECAST_FEATURE_NAMES, Forecaster, ForecastFeatures
from app.forecast import generate_synthetic_forecast_data as forecast_data
from app.risk import (
    RISK_FEATURE_NAMES,
    RiskFeatures,
    RiskScorer,
    generate_synthetic_risk_data,
    linear_shap,
)
from app.training import train_forecast, train_risk
from app.training.learn import LESSONS, MIN_REVIEWED, Registry, forecast_rows, learn, risk_rows

RISK, FORECAST = LESSONS


def test_native_linear_shap_matches_the_shap_package():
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
    monkeypatch.chdir(tmp_path)  # Artifacts land in ./mlruns next to the SQLite store.
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    tracking_uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    result = train_risk.train_and_log(tracking_uri, register=True, rows=1_500)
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
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    result = train_forecast.train_and_log(f"sqlite:///{tmp_path / 'mlflow.db'}", rows=1_200)
    assert set(result["model_uris"]) == {"hours_until_stockout", "delivery_delay_hours"}
    assert result["metrics"]["delivery_delay_hours_p50_mae"] < 15


# Learning from closed cases -----------------------------------------------------------------


def example(risk=None, forecast=None, decision="APPROVED", action="split_shipment", end=None):
    """One row of the API's training view: result, decision, action, stockout, delay."""
    runs = [{"tool": "search_evidence"}]
    if risk is not None:
        features = dict(zip(RISK_FEATURE_NAMES, map(float, risk), strict=True))
        runs.append({"tool": "risk_score", "features": features})
    if forecast is not None:
        features = dict(zip(FORECAST_FEATURE_NAMES, map(float, forecast), strict=True))
        runs.append({"tool": "forecast", "features": features})
    return (json.dumps({"tool_runs": runs}), decision, action, *(end or (None, None)))


SOME = [10, 30, 4, 900, 700]


@pytest.mark.parametrize(
    ("row", "label", "weight"),
    [
        (example(SOME, end=(None, 30)), 1, 1.0),
        (example(SOME, end=(40, 2)), 1, 1.0),
        (example(SOME, end=(None, 2)), 0, 1.0),
        (example(SOME), 1, 0.3),
        (example(SOME, action="hold_for_review"), 0, 0.3),
        (example(SOME, decision="REJECTED"), 0, 0.3),
    ],
)
def test_outcomes_count_fully_and_decisions_a_little(row, label, weight):
    rows = risk_rows([row, example()])  # The second case never used the risk model.
    assert rows.features.tolist() == [SOME]
    assert (rows.targets.tolist(), rows.weights.tolist()) == ([label], [weight])


def test_only_closed_cases_teach_the_forecaster():
    known = [400, 100, 0, 0, 0, 5, 100, 1000]
    rows = forecast_rows(
        [
            example(forecast=known, end=(96.0, 6.0)),
            example(forecast=known, end=(None, 7.0)),
            example(forecast=known),
            example(end=(1.0, 1.0)),
        ]
    )
    assert rows.targets.tolist() == [[96.0, 6.0], [720.0, 7.0]]
    assert len(forecast_rows([])) == 0


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    return Registry(uri)


def test_too_few_closed_cases_change_nothing():
    closed = [example(SOME, end=(None, 30.0))] * (MIN_REVIEWED - 1)
    report = learn(RISK, closed + [example(SOME)] * 100, None)
    assert report["promoted"] is False
    assert report["reviewed"] == MIN_REVIEWED + 99
    assert report["skipped"] == f"needs {MIN_REVIEWED} closed cases"


def test_only_real_outcomes_judge_and_guesses_only_teach():
    rows = risk_rows(
        [example([n, 0, 0, 0, 1], end=(None, 30.0)) for n in range(8)]
        + [example([n, 0, 0, 0, 1]) for n in range(100, 140)]
    )
    past, newest = rows.split()
    assert newest.features[:, 0].tolist() == [6, 7]
    assert set(newest.weights) == {1.0}
    assert len(past) == 46 and past.weights.min() == 0.3


def test_a_model_that_predicts_the_approver_is_not_promoted(registry):
    """Approvers act on every backlog, and the outcomes do not bear that out."""
    matrix, harmful = generate_synthetic_risk_data(100, 21)
    closed = [
        example(row, end=(None, 48.0 if harm else 1.0))
        for row, harm in zip(matrix, harmful, strict=True)
    ]
    undecided = [
        example(row, decision="APPROVED" if row[3] > 3_000 else "REJECTED")
        for row in generate_synthetic_risk_data(800, 22)[0]
    ]
    assert learn(RISK, closed + undecided, registry)["promoted"] is False


def risk_cases(count, seed, harmful):
    """Cases where harm depends on ``harmful`` and not on what the starter data taught."""
    matrix, _ = generate_synthetic_risk_data(count, seed)
    return [example(row, end=(None, 48.0 if harmful(row) else 1.0)) for row in matrix]


def test_a_better_risk_model_is_promoted_and_served(registry):
    # In this shop a backlog is far more dangerous than the starter data says.
    cases = risk_cases(400, 21, lambda row: row[3] > 3_000)
    first = learn(RISK, cases, registry)
    assert first["promoted"] is True and first["version"] == "1"
    errors = first["errors"]
    assert errors["candidate"]["reviewed"] < errors["champion"]["reviewed"]

    scorer = RiskScorer(model_uri="models:/commerce-risk-model@champion")
    busy = scorer.predict(RiskFeatures(200, 0, 0, 7_900, 6_000))
    built_in = RiskScorer().predict(RiskFeatures(200, 0, 0, 7_900, 6_000))
    assert busy["risk_probability"] > built_in["risk_probability"]
    assert busy["explanations"]["method"] == "linear_shap"

    # The same lesson again brings nothing new, so the first version stays in use.
    second = learn(RISK, cases, registry)
    assert second["promoted"] is False and second["version"] == "2"
    client = registry._client
    assert client.get_model_version_by_alias("commerce-risk-model", "champion").version == 1
    assert client.get_model_version_by_alias("commerce-risk-model", "candidate").version == 2


def test_a_better_forecaster_is_promoted_and_served(registry, monkeypatch):
    # Deliveries here take three days longer than the starter data says.
    matrix, targets = forecast_data(160, 31)
    cases = [
        example(forecast=row, end=(float(stockout), float(delay) + 72))
        for row, (stockout, delay) in zip(matrix, targets, strict=True)
    ]
    report = learn(FORECAST, cases, registry)
    assert report["promoted"] is True
    version = report["version"]
    monkeypatch.setenv("FORECAST_MODEL_URI", f"models:/commerce-forecast-model/{version}")
    served = Forecaster.from_environment()
    found = served.predict(ForecastFeatures(500, 100))
    assert found["model"] == f"models:/commerce-forecast-model/{version}"
    assert found["synthetic_training"] is False
    usual = Forecaster().predict(ForecastFeatures(500, 100))
    assert found["delivery_delay_hours"]["p90"] > usual["delivery_delay_hours"]["p90"]


@pytest.mark.parametrize(
    ("reviewed", "starter", "promoted"),
    [(0.5, 1.5, True), (0.99, 0.5, False), (0.5, 2.5, False)],
)
def test_real_outcomes_decide_unless_the_training_went_wrong(reviewed, starter, promoted):
    errors = {
        "candidate": {"reviewed": reviewed, "starter": starter},
        "champion": {"reviewed": 1.0, "starter": 1.0},
        "guess": {"reviewed": 1.2, "starter": 2.0},
    }
    assert learning.better(errors) is promoted


def test_the_command_reads_the_database_and_reports_each_model(monkeypatch, capsys, registry):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def execute(self, query):
            assert "commerce.training_example ORDER BY recorded_at" in query
            return self

        def fetchall(self):
            return [example(SOME)]

    monkeypatch.setattr("psycopg.connect", lambda url: Connection())
    monkeypatch.setattr(sys, "argv", ["learn", "--database-url", "postgresql://unit/db"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module("app.training.learn", run_name="__main__")
    assert done.value.code == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["model"] for line in lines] == ["commerce-risk-model", "commerce-forecast-model"]
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        learning.main([])
    assert "DATABASE_URL" in capsys.readouterr().err
    assert os.environ["MLFLOW_TRACKING_URI"].startswith("sqlite")
