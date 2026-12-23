# Author: Animesh Kumar Dubey
import copy
import json
import math

import numpy as np
import pytest

from ai_risk import evaluation as ev
from ai_risk import train as training
from ai_risk.evaluation import Dataset, Scored
from ai_risk.model import AdditiveModel, load_model
from ai_risk.model_card import _percent, render_model_card
from ai_risk.synthetic import simulate
from tests.conftest import ROOT

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def report() -> dict:
    return json.loads((ROOT / "models/report.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def small_run():
    data = [Dataset.from_synthetic(simulate(3000, seed)) for seed in (1, 2, 3)]
    return training.train_and_evaluate(*data, seed=1, epochs=6, bootstrap_rounds=3)


def test_released_files_belong_together_and_pass_the_gate(report, released_model):
    assert report["model_version"] == released_model.version
    assert ev.release_gate(report) == []
    card = (ROOT / "models/MODEL_CARD.md").read_text(encoding="utf-8")
    assert card == render_model_card(report)
    assert "synthetic data" in card and "—" not in card


def test_released_model_keeps_its_promise_on_new_sessions(released_model):
    data = Dataset.from_synthetic(simulate(8000, seed=4242))
    flagged = data.highest_score(released_model.score).round(4) >= released_model.threshold
    assert flagged[~data.label].mean() <= ev.TARGET_FPR + ev.FPR_TOLERANCE
    assert flagged[data.label].mean() > 0.4


def test_training_gives_a_model_the_service_accepts(small_run):
    model, small_report = small_run
    loaded = AdditiveModel.from_json(json.dumps(model))
    assert loaded.threshold == small_report["models"]["additive"]["threshold"]
    assert small_report["table_error"] <= ev.MAX_TABLE_ERROR
    assert set(small_report["models"]) == {
        "additive",
        "rules",
        "logistic_regression",
        "gradient_boosting",
        "additive_without_light_correction",
    }
    assert set(small_report["groups"]) == {
        "lighting",
        "skin_tone",
        "camera_quality",
        "disability",
        "noise",
        "network",
    }


def test_the_same_seed_gives_the_same_model(small_run):
    data = [Dataset.from_synthetic(simulate(3000, seed)) for seed in (1, 2, 3)]
    again = training.train_and_evaluate(*data, seed=1, epochs=6, bootstrap_rounds=3)
    assert json.dumps(again) == json.dumps(small_run)


def test_the_network_is_zero_at_zero_and_never_goes_down():
    import torch

    torch.manual_seed(3)
    net = training.AdditiveNet()
    with torch.no_grad():
        x = torch.linspace(0, 1, 200)[:, None].expand(-1, len(training.FEATURES))
        curves = net.curves(x)
        masked = net(x, torch.zeros_like(x))
    assert (curves[0] == 0).all()
    assert (curves.diff(dim=0) >= 0).all()
    assert (masked == net.bias).all()


def test_backwards_models_are_refused():
    label = np.array([True, False] * 50)
    with pytest.raises(ValueError, match="wrong way"):
        training.fit_calibration(np.where(label, -1.0, 1.0), label)


def broken_reports(report):
    def edit(change):
        result = copy.deepcopy(report)
        change(result)
        return result

    return {
        "AUPRC": edit(lambda r: r["models"]["additive"]["auprc"].update(value=0.01)),
        "honest sessions": edit(lambda r: r["models"]["additive"]["fpr"].update(value=0.03)),
        "calibrated": edit(lambda r: r["models"]["additive"]["ece"].update(value=0.2)),
        "tables differ": edit(lambda r: r.update(table_error=0.1)),
        "by disability": edit(lambda r: r["fpr_gaps"].update(disability=0.021)),
        "by noise": edit(lambda r: r["fpr_gaps"].update(noise=math.nan)),
    }


@pytest.mark.parametrize(
    "reason",
    ["AUPRC", "honest sessions", "calibrated", "tables differ", "by disability", "by noise"],
)
def test_every_release_check_can_fail(report, reason):
    failures = ev.release_gate(broken_reports(report)[reason])
    assert len(failures) == 1
    assert reason in failures[0]


ARGUMENTS = ["--sessions", "3000", "--epochs", "3", "--bootstrap", "2", "--seed", "4"]


def test_a_failed_gate_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ev, "release_gate", lambda report: ["it is too harsh"])
    out = tmp_path / "models"
    assert training.main([*ARGUMENTS, "--out", str(out)]) == 1
    assert not out.exists()
    assert "it is too harsh" in capsys.readouterr().err


def test_a_passed_gate_writes_model_report_and_card(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "release_gate", lambda report: [])
    logged = {}
    monkeypatch.setattr(
        training, "log_to_mlflow", lambda uri, report, out: logged.update(uri=uri) or "run-1"
    )
    out = tmp_path / "models"
    assert training.main([*ARGUMENTS, "--out", str(out), "--mlflow"]) == 0
    assert load_model(out / "risk_model.json").kind == "additive"
    assert json.loads((out / "report.json").read_text())["seed"] == 4
    assert (out / "MODEL_CARD.md").read_text().startswith("<!-- Author")
    assert logged["uri"] == "sqlite:///mlflow.db"


def test_mlflow_gets_metrics_and_report(tmp_path, report):
    mlflow = pytest.importorskip("mlflow")
    uri = f"sqlite:///{tmp_path}/mlflow.db"
    mlflow.set_tracking_uri(uri)
    mlflow.create_experiment("exam-risk-additive", f"file://{tmp_path}/artifacts")
    run_id = training.log_to_mlflow(uri, report, ROOT / "models")
    run = mlflow.get_run(run_id)
    assert run.data.metrics["additive.auprc"] == report["models"]["additive"]["auprc"]["value"]
    assert run.data.params["seed"] == str(report["seed"])


def test_threshold_flags_at_most_the_target():
    highest = np.linspace(0, 1, 1000)
    label = np.zeros(1000, bool)
    threshold = ev.choose_threshold(highest, label, target=0.02)
    assert (highest.round(4) >= threshold).sum() == 20
    tied = np.full(1000, 0.4)
    assert (tied >= ev.choose_threshold(tied, label, target=0.02)).sum() == 0


@pytest.mark.regression
def test_a_session_counts_as_flagged_if_it_ever_crossed_the_threshold():
    data = Dataset(
        totals={"observed_seconds": np.array([600.0])},
        active={"camera": np.array([True])},
        label=np.array([False]),
        groups={},
        running={"observed_seconds": np.array([[60.0, 180.0, 600.0]])},
    )

    def early_alarm(totals, active):
        # 0.9 before two minutes does not count, 0.7 at three minutes does.
        return np.select(
            [totals["observed_seconds"] < 120, totals["observed_seconds"] < 300], [0.9, 0.7], 0.1
        )

    assert data.highest_score(early_alarm) == [0.7]
    at_end = Dataset(data.totals, data.active, data.label, {})
    assert at_end.highest_score(early_alarm) == [0.1]


def test_calibration_error():
    label = np.array([True, False] * 500)
    assert ev.expected_calibration_error(label, np.full(1000, 0.5)) == pytest.approx(0)
    assert ev.expected_calibration_error(label, np.full(1000, 0.9)) == pytest.approx(0.4)


def test_small_groups_are_shown_but_not_judged():
    label = np.zeros(700, bool)
    flagged = np.zeros(700, bool)
    flagged[:10] = True  # everyone in the smallest group
    size = np.array(["tiny"] * 10 + ["a"] * 340 + ["b"] * 350)
    only_tiny = np.array(["tiny"] * 10 + ["rest"] * 690)
    table = ev.group_table(
        Scored(label, flagged.astype(float), flagged),
        {"size": size, "other": only_tiny, "one": np.array(["x"] * 700)},
    )
    assert table["size"]["tiny"]["fpr"]["value"] == 1
    assert table["size"]["tiny"]["recall"] is None
    gaps = ev.fpr_gaps(table)
    assert gaps["size"] == 0
    assert math.isnan(gaps["other"])  # not judged, so the gate will not pass it
    assert "one" not in gaps


def test_the_model_card_says_so_when_a_group_has_no_sessions():
    assert _percent(None) == "no data"
    assert _percent({"value": 0.5, "low": 0.4, "high": 0.6}) == "50.0% (40.0% to 60.0%)"
