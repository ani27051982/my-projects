"""Tests for the risk evaluation and the command line."""

# Author: Animesh Kumar Dubey
import json

import numpy as np
from typer.testing import CliRunner

from crewops.risk import evaluate
from crewops.risk.cli import app


def test_brier_and_reliability():
    assert evaluate.brier(np.array([1.0, 0.0]), np.array([1, 0])) == 0.0
    assert evaluate.brier(np.array([]), np.array([])) == 0.0
    rel = evaluate.reliability(np.array([0.05, 0.95, 1.0]), np.array([0, 1, 1]), bins=2)
    assert [r["n"] for r in rel] == [1, 2]


def test_evaluate_small_and_write(tmp_path):
    result = evaluate.evaluate(days=2, seed=3, paths=200)
    assert result["days"] == 2 and len(result["per_day"]) == 2
    for block in (result["duty_breach"], result["missed_connection"]):
        assert block["winner"] in ("monte_carlo", "propagation_baseline", "tie")
        assert 0 <= block["brier_monte_carlo"] <= 1
    path = evaluate.write(result, tmp_path / "eval.json")
    assert json.loads(path.read_text())["seed"] == 3


def test_cli_commands(tmp_path):
    runner = CliRunner()
    out = tmp_path / "legs.csv"
    res = runner.invoke(app, ["simulate-day", "--seed", "4", "--storm-hub", "DFW", "--paths", "100", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["legs"] > 200 and out.exists()
    res = runner.invoke(app, ["risk-eval", "--days", "1", "--paths", "100", "--out", str(tmp_path / "r.json")])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "r.json").exists()
    res = runner.invoke(
        app,
        ["solver-timing", "--deadline", "20", "--repeats", "1", "--paths", "300", "--out", str(tmp_path / "t.json")],
    )
    assert res.exit_code == 0, res.output
    timing = json.loads((tmp_path / "t.json").read_text())
    assert timing["problems"] and all(p["status"] in ("OPTIMAL", "FEASIBLE") for p in timing["problems"])


def test_simulate_day_without_an_output_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(app, ["simulate-day", "--seed", "4", "--paths", "100"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["legs"] > 200 and list(tmp_path.iterdir()) == []
