# Author: Animesh Kumar Dubey
"""Every module that is run as a command starts, and the search runs on a cluster too."""

import json
import runpy
import sys

import pytest

from app import kafka, tune


@pytest.mark.parametrize("name", ["registry", "train", "tune", "dataset", "weekly_report"])
def test_commands_explain_themselves(name, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [name, "--help"])
    with pytest.raises(SystemExit) as end:
        runpy.run_module(f"app.{name}", run_name="__main__")
    assert end.value.code == 0 and "usage" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["worker", "analytics", "fx_worker"])
def test_workers_start_as_commands(name, monkeypatch):
    def refuse(*args):
        raise SystemExit("no broker")

    monkeypatch.setattr(kafka, "consumer", refuse)
    monkeypatch.setattr(kafka, "producer", refuse)
    monkeypatch.setenv("PARTNER_BASE_URL", "http://partners")
    with pytest.raises(SystemExit, match="no broker"):
        runpy.run_module(f"app.{name}", run_name="__main__")


def test_search_command_uses_the_cluster_and_real_data(monkeypatch, tmp_path, capsys):
    started, finished = [], []

    class Result:
        config = {"lr": 0.003}
        metrics = {"dr_low": 0.3, "dr": 0.4}

    class Results(list):
        def get_best_result(self):
            return self[0]

    class Tuner:
        def __init__(self, trainable, **kwargs):
            self.storage = kwargs["run_config"].storage_path

        def fit(self):
            assert self.storage == str(tmp_path)
            return Results([Result()])

    monkeypatch.setenv("RAY_ADDRESS", "ray://head:10001")
    monkeypatch.setattr(tune, "real_traffic", lambda data, seed, version: (None, {"rows": 1}))
    monkeypatch.setattr(tune.ray, "is_initialized", lambda: False)
    monkeypatch.setattr(tune.ray, "init", lambda **kwargs: started.append(kwargs))
    monkeypatch.setattr(tune.ray, "shutdown", lambda: finished.append(True))
    monkeypatch.setattr(tune.tune, "with_parameters", lambda fn, **kwargs: fn)
    monkeypatch.setattr(tune.tune, "Tuner", Tuner)
    assert tune.main(["--data", str(tmp_path), "--storage", str(tmp_path)]) == 0
    assert started == [{"address": "ray://head:10001", "log_to_driver": False}] and finished
    assert json.loads(capsys.readouterr().out)["best_dr"] == 0.4
