# Author: Animesh Kumar Dubey
"""The top-level `crewops` command, `crewops serve`, and `crewops ml register` against a temporary MLflow store."""
import json

import pytest
from typer.testing import CliRunner

from crewops import cli
from crewops.forecaster.bundle import resolve_uri
from crewops.ml.cli import app as ml_app

runner = CliRunner()


def test_sub_apps_are_mounted():
    for group, command in (("ml", "register"), ("risk", "risk-eval"), ("notam", "eval")):
        result = runner.invoke(cli.app, [group, command, "--help"])
        assert result.exit_code == 0, result.output
    listing = runner.invoke(cli.app, ["services"])
    assert listing.exit_code == 0 and "crewops.forecaster.service:build_default" in listing.output


def test_serve_runs_each_service_factory_with_uvicorn(monkeypatch):
    import importlib

    import uvicorn

    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda target, **kw: calls.append((target, kw)))
    monkeypatch.delenv("PORT", raising=False)
    result = runner.invoke(cli.app, ["serve", "delay-forecaster"])
    assert result.exit_code == 0, result.output
    target, kw = calls[-1]
    assert target == "crewops.forecaster.service:build_default" and kw["factory"] is True
    assert kw["port"] == 8004 and kw["host"] == "0.0.0.0" and kw["workers"] == 1
    assert runner.invoke(cli.app, ["serve", "risk", "--port", "9000", "--log-level", "DEBUG"]).exit_code == 0
    assert calls[-1][1]["port"] == 9000 and calls[-1][1]["log_level"] == "debug"
    monkeypatch.setenv("PORT", "8080")
    assert runner.invoke(cli.app, ["serve", "notam"]).exit_code == 0 and calls[-1][1]["port"] == 8080
    bad = runner.invoke(cli.app, ["serve", "graph-builder"])
    assert bad.exit_code == 2 and "unknown service" in bad.output
    for spec in cli.SERVICES.values():  # every factory string points at a real function
        module, func = spec.factory.split(":")
        assert callable(getattr(importlib.import_module(module), func))


@pytest.fixture
def bundle(tmp_path):
    folder = tmp_path / "nightly" / "delay-gnn"
    folder.mkdir(parents=True)
    (folder / "bundle.json").write_text(json.dumps({"meta": {"version": "delay-gnn-20261223"}}))
    (folder / "gnn.pt").write_bytes(b"weights")
    return folder


def test_register_sets_alias_in_a_local_file_store(bundle, tmp_path, monkeypatch):
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    store = tmp_path / "mlruns"
    first = runner.invoke(ml_app, ["register", "--bundle", str(bundle), "--alias", "candidate", "--mlruns",
                                   str(store)])
    assert first.exit_code == 0, first.output
    out = json.loads(first.output.strip().splitlines()[-1])
    assert out["version"] == 1 and out["model_uri"] == "models:/delay-gnn@candidate"
    assert out["model_version"] == "delay-gnn-20261223"
    second = runner.invoke(ml_app, ["register", "--bundle", str(bundle), "--alias", "champion", "--mlruns",
                                    str(store)])
    assert json.loads(second.output.strip().splitlines()[-1])["version"] == 2
    from mlflow import MlflowClient

    client = MlflowClient()
    assert str(client.get_model_version_by_alias("delay-gnn", "candidate").version) == "1"
    assert str(client.get_model_version_by_alias("delay-gnn", "champion").version) == "2"
    folder = resolve_uri("models:/delay-gnn@champion")  # what the forecaster's MODEL_URI resolves to
    assert sorted(p.name for p in folder.iterdir()) == ["bundle.json", "gnn.pt"]


def test_register_uses_mlflow_tracking_uri_and_rejects_bad_input(bundle, tmp_path, monkeypatch):
    server = tmp_path / "server-store"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", server.as_uri())
    result = runner.invoke(cli.app, ["ml", "register", "--bundle", str(bundle), "--name", "delay-gnn-x"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["tracking_uri"] == server.as_uri()
    missing = runner.invoke(ml_app, ["register", "--bundle", str(tmp_path / "none")])
    assert missing.exit_code == 2 and "no bundle.json" in missing.output
    alias = runner.invoke(ml_app, ["register", "--bundle", str(bundle), "--alias", "production"])
    assert alias.exit_code == 2 and "alias must be one of" in alias.output


def test_register_needs_a_store(bundle, monkeypatch):
    from crewops.ml import tracking

    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    with pytest.raises(ValueError, match="MLFLOW_TRACKING_URI"):
        tracking.register_bundle(bundle)
    assert tracking._transient(ConnectionError()) and not tracking._transient(ValueError())
