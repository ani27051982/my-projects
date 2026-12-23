# Author: Animesh Kumar Dubey
"""The top-level `crewops` command, `crewops serve`, and `crewops ml register` against a temporary MLflow store."""

import json
import os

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
    import logging

    import uvicorn

    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda target, **kw: calls.append((target, kw)))
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("CREWOPS_SERVICE", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    root_before = list(logging.getLogger().handlers), logging.getLogger().level
    result = runner.invoke(cli.app, ["serve", "delay-forecaster"])
    assert result.exit_code == 0, result.output
    target, kw = calls[-1]
    assert target == "crewops.cli:service_app" and kw["factory"] is True and kw["log_config"] is None
    assert kw["port"] == 8004 and kw["host"] == "0.0.0.0" and kw["workers"] == 1
    assert os.environ["CREWOPS_SERVICE"] == "forecaster"
    assert runner.invoke(cli.app, ["serve", "risk", "--port", "9000", "--log-level", "DEBUG"]).exit_code == 0
    assert calls[-1][1]["port"] == 9000 and calls[-1][1]["log_level"] == "debug"
    assert runner.invoke(cli.app, ["serve", "graph-builder"]).exit_code == 0 and calls[-1][1]["port"] == 8003
    assert os.environ["CREWOPS_SERVICE"] == "graph-builder"
    monkeypatch.setenv("PORT", "8080")
    assert runner.invoke(cli.app, ["serve", "notam"]).exit_code == 0 and calls[-1][1]["port"] == 8080
    bad = runner.invoke(cli.app, ["serve", "crew-ops-api"])
    assert bad.exit_code == 2 and "unknown service" in bad.output
    for spec in cli.SERVICES.values():  # every factory string points at a real function
        module, func = spec.factory.split(":")
        assert callable(getattr(importlib.import_module(module), func))
    logging.getLogger().handlers[:] = root_before[0]
    logging.getLogger().setLevel(root_before[1])
    logging.captureWarnings(False)


def test_service_app_configures_logs_then_builds_the_named_service(monkeypatch):
    import logging

    from crewops.common import logs

    root = logging.getLogger()
    before = list(root.handlers), root.level
    monkeypatch.setenv("CREWOPS_SERVICE", "graph")
    monkeypatch.setenv("SNAPSHOT_EVERY", "0")
    monkeypatch.setenv("SIM_SEED_STATE", "0")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    sentinel = object()
    import crewops.graph.service as graph_service

    monkeypatch.setattr(graph_service, "build_default", lambda: sentinel)
    try:
        assert cli.service_app() is sentinel
        ours = [h for h in root.handlers if getattr(h, "_crewops_handler", False)]
        assert len(ours) == 1 and isinstance(ours[0].formatter, logs.JsonFormatter)
        assert ours[0].formatter.service == "graph-builder"
    finally:
        root.handlers[:] = before[0]
        root.setLevel(before[1])
        logging.captureWarnings(False)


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
    first = runner.invoke(ml_app, ["register", "--bundle", str(bundle), "--alias", "candidate", "--mlruns", str(store)])
    assert first.exit_code == 0, first.output
    out = json.loads(first.output.strip().splitlines()[-1])
    assert out["version"] == 1 and out["model_uri"] == "models:/delay-gnn@candidate"
    assert out["model_version"] == "delay-gnn-20261223"
    second = runner.invoke(ml_app, ["register", "--bundle", str(bundle), "--alias", "champion", "--mlruns", str(store)])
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


def test_import_warnings_are_held_then_shown_or_logged(monkeypatch, caplog):
    import logging
    import warnings

    def held():
        return warnings.WarningMessage(FutureWarning("old api"), FutureWarning, "lib.py", 7)

    shown = []
    monkeypatch.setattr(warnings, "showwarning", lambda *a, **k: shown.append(a[0]))
    cli.IMPORT_WARNINGS[:] = [held()]
    assert runner.invoke(cli.app, ["services"]).exit_code == 0
    assert [str(m) for m in shown] == ["old api"] and cli.IMPORT_WARNINGS == []
    cli.IMPORT_WARNINGS[:] = [held()]
    with caplog.at_level(logging.WARNING, logger="py.warnings"):
        cli._replay_import_warnings(to_log=True)
    assert "lib.py:7: FutureWarning: old api" in caplog.text and cli.IMPORT_WARNINGS == []


def test_register_passes_on_registry_errors_other_than_already_exists(bundle, tmp_path, monkeypatch):
    from mlflow import MlflowClient
    from mlflow.exceptions import MlflowException

    from crewops.ml import tracking

    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    calls = []

    def refuse(self, name, *args, **kwargs):
        calls.append(name)
        raise MlflowException("not allowed to create models", error_code="PERMISSION_DENIED")

    monkeypatch.setattr(MlflowClient, "create_registered_model", refuse)
    with pytest.raises(MlflowException, match="not allowed"):
        tracking.register_bundle(bundle, name="delay-gnn-denied", tracking_dir=tmp_path / "mlruns")
    assert calls == ["delay-gnn-denied"]  # not a transient error, so not retried
