"""The typer CLI, a tiny Ray Tune search, and one slow check on the real 2013 data."""

# Author: Animesh Kumar Dubey
import json
import logging
from dataclasses import replace

import numpy as np
import pytest
import typer
from typer.testing import CliRunner

from crewops.ml import cli
from crewops.ml.synthetic import synthetic_network

runner = CliRunner()


@pytest.fixture
def small_data(monkeypatch):
    legs, weather = synthetic_network(days=8, tails=6, day_step=15, seed=2)
    monkeypatch.setattr(cli, "load_data", lambda data: (legs, weather, cli.SYNTHETIC_SPLITS))
    return legs, weather


def test_train_backtest_gate_commands(tmp_path, small_data, monkeypatch):
    bundle, mlruns, results = tmp_path / "bundle", tmp_path / "mlruns", tmp_path / "results.json"
    calls = {}

    def fake_tune(ds, base, num_samples, storage_path):
        calls["samples"] = num_samples
        return {"best_config": {"hidden": 16}, "best_val_pinball": 1.0, "trials": [], "train_config": base}

    monkeypatch.setattr("crewops.ml.tune.tune_gnn", fake_tune)
    out = runner.invoke(
        cli.app,
        [
            "train",
            "--data",
            "synthetic",
            "--out",
            str(bundle),
            "--mlruns",
            str(mlruns),
            "--max-epochs",
            "1",
            "--hidden",
            "8",
            "--hgb-max-rows",
            "500",
            "--tune",
            "--tune-samples",
            "2",
        ],
    )
    assert out.exit_code == 0, out.output
    assert "saved" in out.output and calls["samples"] == 2
    meta = json.loads((bundle / "bundle.json").read_text())["meta"]
    assert meta["mlflow_run_id"] and meta["tune"]["best_config"] == {"hidden": 16}
    assert meta["config"]["hidden"] == 16 and (bundle / "history.json").exists()

    out = runner.invoke(
        cli.app,
        ["backtest", "--data", "synthetic", "--bundle", str(bundle), "--out", str(results), "--mlruns", str(mlruns)],
    )
    assert out.exit_code == 0, out.output
    doc = json.loads(results.read_text())
    assert set(doc["splits"]) == {"test", "val", "calib"} and "gate" in doc and doc["data"] == "synthetic"
    assert "winner" in out.output

    out = runner.invoke(cli.app, ["gate", "--results", str(results)])
    assert out.exit_code == (0 if doc["gate"]["passed"] else 1)
    passing = {
        "models": {
            m: {"calibrated": {"overall": {"pinball": p, "coverage_80": 0.8}, "by_horizon": {}}}
            for m, p in (("gnn", 1.0), ("propagation", 2.0), ("hgb", 3.0))
        }
    }
    good = tmp_path / "good.json"
    good.write_text(json.dumps(passing))
    out = runner.invoke(cli.app, ["gate", "--results", str(good)])
    assert out.exit_code == 0 and "gate passed" in out.output
    out = runner.invoke(cli.app, ["gate", "--results", str(good), "--candidate", "hgb", "--no-per-horizon"])
    assert out.exit_code == 1 and "not below" in out.output


def test_load_data_sources(monkeypatch):
    legs, weather, splits = cli.load_data("synthetic")
    assert splits == cli.SYNTHETIC_SPLITS and len(legs) > 0
    from crewops.data import nyc

    monkeypatch.setattr(nyc, "load_legs", lambda: "legs")
    monkeypatch.setattr(nyc, "load_weather", lambda: "weather")
    assert cli.load_data("nyc")[:2] == ("legs", "weather")
    with pytest.raises(typer.BadParameter):
        cli.load_data("bts")
    assert cli.artifacts_dir().name == "artifacts" and cli.mlruns_dir().name == "mlruns"


def test_tiny_ray_tune_search(tiny_ds, tiny_cfg, tmp_path):
    from ray import tune as ray_tune

    from crewops.ml.tune import default_space, tune_gnn

    space = {"hidden": ray_tune.grid_search([8, 16]), "lr": 3e-3}
    report = tune_gnn(
        tiny_ds, replace(tiny_cfg, max_epochs=1), num_samples=1, space=space, storage_path=tmp_path / "ray", cpus=2
    )
    assert len(report["trials"]) == 2
    assert report["best_config"]["hidden"] in (8, 16) and np.isfinite(report["best_val_pinball"])
    assert report["train_config"].hidden == report["best_config"]["hidden"]
    assert set(default_space()) == {"hidden", "lr", "dropout"}


@pytest.mark.slow
def test_real_2013_features_are_leak_free_and_complete():
    """Loads the real nycflights13 legs (about 2 s) and checks one month end to end."""
    from crewops.data import nyc
    from crewops.graph.features import FeatureEncoder
    from crewops.ml.dataset import build_dataset

    legs, weather = nyc.load_legs(), nyc.load_weather()
    assert len(legs) > 300_000
    jan = legs[legs.sched_dep.dt.month == 1]
    frame = FeatureEncoder().leg_features(jan, weather)
    assert len(frame) == 3 * len(jan)
    assert (frame.prev_connects == 0).all()  # only NYC departures: the inbound leg is never in the data
    known = frame.prev_arr_known == 1
    assert known.mean() > 0.5
    ds = build_dataset(
        legs[legs.sched_dep.dt.month <= 4],
        weather,
        {"train": [1], "val": [2], "calib": [3], "test": [4]},
        train_fraction=0.2,
    )
    assert ds.meta["train_days"] == 6
    graph = ds.graphs("val")[0]
    assert graph["leg"].num_nodes > 1000


def test_train_without_tuning_keeps_the_given_config(tmp_path, small_data, monkeypatch):
    def no_tune(*args, **kwargs):
        raise AssertionError("tune_gnn must not run without --tune")

    monkeypatch.setattr("crewops.ml.tune.tune_gnn", no_tune)
    bundle = tmp_path / "bundle"
    out = runner.invoke(
        cli.app,
        [
            "train",
            "--data",
            "synthetic",
            "--out",
            str(bundle),
            "--mlruns",
            str(tmp_path / "mlruns"),
            "--max-epochs",
            "1",
            "--hidden",
            "8",
            "--hgb-max-rows",
            "500",
        ],
    )
    assert out.exit_code == 0, out.output
    assert "tune best" not in out.output and "saved" in out.output
    meta = json.loads((bundle / "bundle.json").read_text())["meta"]
    assert "tune" not in meta and meta["config"]["hidden"] == 8 and meta["mlflow_run_id"]


def test_a_failed_gate_reaches_the_log_store(tmp_path, monkeypatch):
    """The alert ModelGateFailed reads the line in Loki; standard output alone never gets there."""
    from types import SimpleNamespace

    sent, closed = [], []

    class Handler(logging.Handler):
        def emit(self, record):
            sent.append(record.getMessage())

    def configure(service, set_global):
        assert (service, set_global) == ("ml-pipeline", False)
        handler = Handler()
        logging.getLogger().addHandler(handler)
        return SimpleNamespace(shutdown=lambda: (closed.append(1), logging.getLogger().removeHandler(handler)))

    monkeypatch.setattr(cli.logs, "configure_otlp", configure)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"models": {}}))
    out = runner.invoke(cli.app, ["gate", "--results", str(bad)])
    assert out.exit_code == 1 and "gate failed" in out.output
    assert sent == ["gate failed"] and closed == [1]
