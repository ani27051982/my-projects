# Author: Animesh Kumar Dubey
"""MLflow trainers, driven by an in-memory fake of the MLflow API."""

import sys
import types
from contextlib import contextmanager

import pytest

from app.training import train_forecast, train_risk


class FakeMlflow:
    def __init__(self):
        self.tracking_uri = None
        self.experiment = None
        self.params = {}
        self.metrics = {}
        self.logged = []
        self.registered_version = "4"

    # mlflow
    def set_tracking_uri(self, uri):
        self.tracking_uri = uri

    def set_experiment(self, name):
        self.experiment = name

    @contextmanager
    def start_run(self):
        yield types.SimpleNamespace(info=types.SimpleNamespace(run_id="run-123"))

    def log_params(self, params):
        self.params.update(params)

    def log_metrics(self, metrics):
        self.metrics.update(metrics)

    # mlflow.sklearn
    def log_model(self, **kwargs):
        self.logged.append(kwargs)
        version = self.registered_version if kwargs.get("registered_model_name") else None
        return types.SimpleNamespace(
            model_uri=f"models:/m-{len(self.logged)}", registered_model_version=version
        )

    # mlflow.models.infer_signature
    def infer_signature(self, model_input, model_output):
        return (
            "signature",
            getattr(model_input, "shape", None),
            getattr(model_output, "shape", None),
        )

    def modules(self):
        return self, self, self.infer_signature


def test_train_risk_logs_metrics_model_and_registers():
    fake = FakeMlflow()
    result = train_risk.train_and_log(
        "sqlite:///unit.db", register=True, rows=800, mlflow_modules=fake.modules()
    )
    assert fake.tracking_uri == "sqlite:///unit.db"
    assert fake.experiment == "commerce-risk"
    assert {"roc_auc", "brier_score", "log_loss"} <= set(fake.metrics)
    assert fake.metrics["roc_auc"] > 0.9
    assert 0 <= fake.metrics["brier_score"] < 0.2
    assert fake.params["data"] == "synthetic"
    logged = fake.logged[0]
    assert logged["registered_model_name"] == "commerce-risk-model"
    assert logged["pyfunc_predict_fn"] == "predict_proba"
    assert logged["signature"][0] == "signature"
    assert logged["input_example"].shape == (5, 5)
    assert result["registered_version"] == "4"
    assert result["run_id"] == "run-123"


def test_train_risk_without_registration_or_tracking_uri():
    fake = FakeMlflow()
    result = train_risk.train_and_log(None, rows=600, mlflow_modules=fake.modules())
    assert fake.tracking_uri is None
    assert fake.logged[0]["registered_model_name"] is None
    assert result["registered_version"] is None and result["registered_model"] is None


def test_train_forecast_logs_quantile_metrics_and_median_models():
    fake = FakeMlflow()
    result = train_forecast.train_and_log(
        "http://mlflow.unit:5000", rows=900, mlflow_modules=fake.modules()
    )
    assert fake.tracking_uri == "http://mlflow.unit:5000"
    assert "hours_until_stockout_p50_mae" in fake.metrics
    assert "delivery_delay_hours_pinball_p90" in fake.metrics
    assert 0 <= fake.metrics["delivery_delay_hours_p10_p90_coverage"] <= 1
    assert [item["name"] for item in fake.logged] == [
        "hours_until_stockout_p50",
        "delivery_delay_hours_p50",
    ]
    assert fake.logged[0]["skops_trusted_types"] == train_forecast.TRUSTED_TYPES
    assert set(result["model_uris"]) == {"hours_until_stockout", "delivery_delay_hours"}


def install_fake_mlflow(monkeypatch, fake):
    mlflow = types.ModuleType("mlflow")
    sklearn_module = types.ModuleType("mlflow.sklearn")
    models_module = types.ModuleType("mlflow.models")
    for name in ("set_tracking_uri", "set_experiment", "start_run", "log_params", "log_metrics"):
        setattr(mlflow, name, getattr(fake, name))
    sklearn_module.log_model = fake.log_model
    models_module.infer_signature = fake.infer_signature
    mlflow.sklearn = sklearn_module
    mlflow.models = models_module
    monkeypatch.setitem(sys.modules, "mlflow", mlflow)
    monkeypatch.setitem(sys.modules, "mlflow.sklearn", sklearn_module)
    monkeypatch.setitem(sys.modules, "mlflow.models", models_module)


@pytest.mark.parametrize("register", [True, False])
def test_train_risk_cli_imports_mlflow_lazily(monkeypatch, capsys, register):
    fake = FakeMlflow()
    install_fake_mlflow(monkeypatch, fake)
    argv = ["--tracking-uri", "sqlite:///cli.db", "--rows", "600"]
    assert train_risk.main(argv + (["--register"] if register else [])) == 0
    output = capsys.readouterr().out
    assert "run run-123" in output
    assert ("registered models:/commerce-risk-model/4" in output) is register


def test_train_forecast_cli(monkeypatch, capsys):
    fake = FakeMlflow()
    install_fake_mlflow(monkeypatch, fake)
    assert train_forecast.main(["--rows", "700"]) == 0
    assert "hours_until_stockout_p50_mae" in capsys.readouterr().out
