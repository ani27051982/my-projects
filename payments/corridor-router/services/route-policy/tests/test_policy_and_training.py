# Author: Animesh Kumar Dubey
import json

import numpy as np
import pytest
import torch

from app import train
from app.features import encode_candidates
from app.fx import FxSpreadForecaster
from app.model import RouteNet, TrainConfig, train_policy
from app.policy import NeuralLinearPolicy


def test_training_report_and_export(trained):
    policy, report, out = trained
    assert (
        report["rows"] == 1500
        and report["train_rows"] == 1050
        and report["calibration_rows"] == 150
    )
    assert set(report["offline_estimates"]) == {"candidate", "static_rule"}
    est = report["offline_estimates"]["candidate"]
    assert est["dr_low"] <= est["dr"] <= est["dr_high"]
    assert json.loads((out / "report.json").read_text())["version"] == policy.version
    assert policy.metadata["report"]["catalog_version"] == report["catalog_version"]


def test_numpy_inference_matches_pytorch():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(200, 12)).astype(np.float32)
    success = (rng.random(200) < 0.7).astype(float)
    policy, report, net = train_policy(
        x,
        success,
        rng.uniform(20, 80, 200),
        rng.uniform(1, 40, 200),
        rng.normal(0.3, 0.2, 200),
        "test",
        TrainConfig(epochs=2),
    )
    assert isinstance(net, RouteNet) and report["embedding_dim"] == 32
    with torch.no_grad():
        logit, cost, hours = net(torch.as_tensor(x))
    preds = policy.predict(x)
    assert np.allclose(preds.p_success, torch.sigmoid(logit).numpy(), atol=1e-5)
    assert np.allclose(preds.cost_bps, np.maximum(cost.numpy() * 100, 0), atol=1e-3)
    assert np.allclose(preds.hours, torch.nn.functional.softplus(hours).numpy() * 72, atol=1e-3)


def test_decisions_are_deterministic_and_valid(trained, eur_context, eur_routes):
    policy, _, _ = trained
    x = encode_candidates(eur_context, eur_routes)
    a = policy.decide(x, "payout-42")
    b = policy.decide(x, "payout-42")
    assert a.index == b.index and np.allclose(a.propensities, b.propensities)
    assert np.isclose(a.propensities.sum(), 1.0)
    assert a.propensities[a.index] > 0
    assert a.predictions.expected_reward().shape == (3,)


def test_single_route_and_all_weak_routes(trained, eur_context, eur_routes):
    policy, _, _ = trained
    one = encode_candidates(eur_context, eur_routes[:1])
    assert policy.choice_probabilities(one, np.random.default_rng(0)).tolist() == [1.0]
    policy.min_success = 1.1  # nothing passes: every route stays eligible
    try:
        probs = policy.choice_probabilities(
            encode_candidates(eur_context, eur_routes), np.random.default_rng(0)
        )
        assert np.all(probs > 0)
    finally:
        policy.min_success = 0.2


def test_save_and_load_round_trip(trained, tmp_path):
    policy, _, _ = trained
    path = tmp_path / "p.npz"
    policy.save(path)
    loaded = NeuralLinearPolicy.load(path, epsilon=0.1)
    assert loaded.version == policy.version and loaded.epsilon == 0.1
    for k in policy.weights:
        assert np.array_equal(loaded.weights[k], policy.weights[k])


def test_cli_main(tmp_path, capsys):
    code = train.main(["--rows", "400", "--epochs", "1", "--seed", "2", "--out", str(tmp_path)])
    report = json.loads(capsys.readouterr().out)
    assert report["rows"] == 400 and report["promote"] is False
    assert code == 0, "a refused model is a result, not an error that a job should try again"
    assert (tmp_path / "policy.npz").exists()


def test_a_candidate_gets_no_credit_for_routes_the_log_never_tried(trained):
    forecaster = FxSpreadForecaster.load(trained[2] / "fx_forecaster.joblib")
    log = train.log_traffic(6000, 3, forecaster)
    # As if the policy that logged this had given every other route no chance at all.
    certain = [np.eye(len(p))[a] for p, a in zip(log["probs"], log["actions"], strict=True)]
    _, report = train.fit_and_evaluate(
        {**log, "probs": certain}, TrainConfig(epochs=10, seed=3), "blind"
    )
    assert report["promote"] is False, "only the model's own guess speaks for it"


@pytest.mark.parametrize("rows", [10])
def test_pad(rows):
    padded = train._pad([np.ones(2), np.ones(4)], 4)
    assert padded.shape == (2, 4) and padded[0, 2] == 0
