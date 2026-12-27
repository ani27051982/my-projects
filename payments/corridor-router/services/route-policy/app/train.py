# Author: Animesh Kumar Dubey
"""Offline training pipeline: forecast, log, train, calibrate, evaluate, export.

Run from services/route-policy:

    python -m app.train --rows 20000 --out models [--mlflow-uri sqlite:///mlflow.db]

Steps:
1. A scikit-learn FX spread forecaster learns from simulated settlement reports.
2. A logging policy (the static cheapest-price rule with 40% random exploration)
   routes simulated payouts and records the probability of each choice. Every
   route's forecast spread and the health of its partner are part of its features.
   Partners have bad spells, so the log shows what a falling health score means.
3. The first 70% of the log (by time) trains the PyTorch network and posterior.
4. The next 10% fits an isotonic calibration of the success probability.
5. The last 20% evaluates the new policy, the static rule and the logging policy
   with IPS, SNIPS and doubly robust estimates; the simulator also gives each
   policy's true value, which a real system never has.
6. With --data, steps 1 and 2 use real traffic exported by app/dataset.py instead of
   the simulator, and there is no true value to compare with.
7. The model is written as policy.npz and policy.onnx with fx_forecaster.joblib
   and report.json, and optionally logged and registered in MLflow.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from sklearn.isotonic import IsotonicRegression

from app import fx
from app.catalog import CATALOG_VERSION
from app.dataset import load_decisions, load_spreads
from app.features import Context, Route, encode_candidates
from app.model import TrainConfig, train_policy
from app.onnx_export import export as export_onnx
from app.ope import LoggedBatch, evaluate, promote, without_guesses
from app.policy import NeuralLinearPolicy
from app.simulator import CorridorSimulator, rules_choice

LOGGING_EPSILON = 0.4
TRAIN_SHARE = 0.7
CALIBRATION_SHARE = 0.1
MIN_REAL_DECISIONS = 2000
MIN_REAL_SPREADS = 500


def spread_history(rows: int, seed: int) -> tuple[list[tuple[Context, Route]], np.ndarray]:
    """Observed spreads from simulated settlement reports, one per (payout, route)."""
    sim = CorridorSimulator(seed=seed)
    pairs: list[tuple[Context, Route]] = []
    spreads: list[float] = []
    for _ in range(rows):
        ctx = sim.sample_context()
        for route in sim.candidates(ctx):
            pairs.append((ctx, route))
            spreads.append(sim.sample_spread(ctx, route))
    return pairs, np.array(spreads)


def train_forecaster(rows: int, seed: int, version: str) -> fx.FxSpreadForecaster:
    return fit_forecaster(*spread_history(rows, seed), seed, version)


def fit_forecaster(
    pairs: list[tuple[Context, Route]], spreads: np.ndarray, seed: int, version: str
) -> fx.FxSpreadForecaster:
    """Learn from the first 80% and measure on the rest."""
    cut = int(len(pairs) * 0.8)
    x = np.stack([fx.spread_features(c, r) for c, r in pairs[:cut]])
    model = fx.FxSpreadForecaster.fit(x, spreads[:cut], version=version, seed=seed)
    model.metrics = fx.evaluate(model, pairs[cut:], spreads[cut:])
    return model


def log_traffic(rows: int, seed: int, forecaster: fx.FxSpreadForecaster) -> dict:
    """Route simulated payouts with the logging policy and keep everything OPE needs."""
    sim = CorridorSimulator(seed=seed)
    rng = np.random.default_rng(seed + 1)
    contexts = [sim.sample_context() for _ in range(rows)]
    candidate_sets = [sim.candidates(c) for c in contexts]
    flat = forecaster.predict_rows(
        [(c, r) for c, routes in zip(contexts, candidate_sets, strict=True) for r in routes]
    )
    feats, actions, probs, outcomes, strengths = [], [], [], [], []
    pos = 0
    for ctx, routes in zip(contexts, candidate_sets, strict=True):
        k = len(routes)
        spread = {r.route_id: f.p50 for r, f in zip(routes, flat[pos : pos + k], strict=True)}
        pos += k
        strength, health = zip(*(sim.partner_state() for _ in routes), strict=True)
        p = np.full(k, LOGGING_EPSILON / k)
        p[rules_choice(ctx, routes)] += 1.0 - LOGGING_EPSILON
        a = int(rng.choice(k, p=p))
        outcomes.append(sim.outcome(ctx, routes[a], strength[a]))
        ids = [r.route_id for r in routes]
        feats.append(encode_candidates(ctx, routes, dict(zip(ids, health, strict=True)), spread))
        actions.append(a)
        probs.append(p)
        strengths.append(strength)
    return {
        "sim": sim,
        "feats": feats,
        "actions": np.array(actions),
        "probs": probs,
        "rewards": np.array([o.reward for o in outcomes]),
        "success": np.array([float(o.success) for o in outcomes]),
        "cost": np.array([o.cost_bps for o in outcomes]),
        "hours": np.array([o.hours for o in outcomes]),
        "contexts": contexts,
        "candidates": candidate_sets,
        "strengths": strengths,
    }


def _pad(rows: list[np.ndarray], width: int) -> np.ndarray:
    out = np.zeros((len(rows), width))
    for i, r in enumerate(rows):
        out[i, : len(r)] = r
    return out


def calibration_metrics(p: np.ndarray, y: np.ndarray, bins: int = 10) -> dict[str, float]:
    """Brier score and expected calibration error of success probabilities."""
    edges = np.linspace(0.0, 1.0, bins + 1)
    idx = np.clip(np.digitize(p, edges) - 1, 0, bins - 1)
    ece = 0.0
    for b in range(bins):
        mask = idx == b
        if mask.any():
            ece += mask.mean() * abs(p[mask].mean() - y[mask].mean())
    return {"brier": round(float(np.mean((p - y) ** 2)), 5), "ece": round(float(ece), 5)}


def fit_calibration(policy: NeuralLinearPolicy, x: np.ndarray, y: np.ndarray) -> None:
    """Fit isotonic regression of observed success on predicted success, store it in weights."""
    iso = IsotonicRegression(y_min=0.001, y_max=0.999, out_of_bounds="clip")
    iso.fit(policy.raw_success(x), y)
    policy.weights["cal_x"] = np.asarray(iso.X_thresholds_, dtype=np.float64)
    policy.weights["cal_y"] = np.asarray(iso.y_thresholds_, dtype=np.float64)


def fit_and_evaluate(
    log: dict, config: TrainConfig, version: str
) -> tuple[NeuralLinearPolicy, dict]:
    """Train on the first 70%, calibrate on the next 10%, evaluate on the last 20%."""
    rows = len(log["actions"])
    n_train = int(rows * TRAIN_SHARE)
    n_cal = int(rows * (TRAIN_SHARE + CALIBRATION_SHARE))
    tr, cal, te = slice(0, n_train), slice(n_train, n_cal), slice(n_cal, rows)

    chosen_x = np.stack([f[a] for f, a in zip(log["feats"], log["actions"], strict=True)])
    policy, train_report, _ = train_policy(
        chosen_x[tr],
        log["success"][tr],
        log["cost"][tr],
        log["hours"][tr],
        log["rewards"][tr],
        version=version,
        config=config,
    )
    raw_test = policy.raw_success(chosen_x[te])
    fit_calibration(policy, chosen_x[cal], log["success"][cal])
    calibration = {
        "raw": calibration_metrics(raw_test, log["success"][te]),
        "calibrated": calibration_metrics(policy.calibrate(raw_test), log["success"][te]),
    }

    rng = np.random.default_rng(config.seed + 2)
    new_probs, rule_probs, q_hat = [], [], []
    true_new, true_rules, true_logging, true_best = [], [], [], []
    sim = log["sim"]
    width = max(len(r) for r in log["candidates"][te])
    strengths = [None] * (rows - n_cal) if sim is None else log["strengths"][te]
    for x, ctx, routes, lp, strength in zip(
        log["feats"][te],
        log["contexts"][te],
        log["candidates"][te],
        log["probs"][te],
        strengths,
        strict=True,
    ):
        p_new = policy.choice_probabilities(x, rng)
        p_rule = np.zeros(len(routes))
        p_rule[rules_choice(ctx, routes)] = 1.0
        new_probs.append(p_new)
        rule_probs.append(p_rule)
        q_hat.append(policy.predict(x).expected_reward())
        if sim is None:
            continue
        truth = np.array(
            [sim.expected_reward(ctx, r, s) for r, s in zip(routes, strength, strict=True)]
        )
        true_new.append(float(p_new @ truth))
        true_rules.append(float(p_rule @ truth))
        true_logging.append(float(lp @ truth))
        true_best.append(float(truth.max()))

    actions = log["actions"][te]
    logged_prob = np.array([p[a] for p, a in zip(log["probs"][te], actions, strict=True)])
    common = {
        "logged_action": actions,
        "logged_prob": logged_prob,
        "reward": log["rewards"][te],
    }
    guess = _pad(q_hat, width)
    proven = without_guesses(guess, _pad(log["probs"][te], width))
    est_new = evaluate(LoggedBatch(target_probs=_pad(new_probs, width), q_hat=proven, **common))
    est_rules = evaluate(LoggedBatch(target_probs=_pad(rule_probs, width), q_hat=guess, **common))
    live_value = float(log["rewards"][te].mean())  # on-policy value of the logging policy
    report = {
        "version": version,
        "catalog_version": CATALOG_VERSION,
        "rows": rows,
        "train_rows": n_train,
        "calibration_rows": n_cal - n_train,
        "test_rows": rows - n_cal,
        "config": {
            k: getattr(config, k) for k in ("epochs", "lr", "prior_precision", "hidden", "embed")
        },
        "train": {k: v for k, v in train_report.items() if k != "train_loss"},
        "final_train_loss": round(train_report["train_loss"][-1], 5),
        "calibration": calibration,
        "offline_estimates": {"candidate": est_new.as_dict(), "static_rule": est_rules.as_dict()},
        "logging_policy_value": round(live_value, 5),
        "simulator_truth": {}
        if sim is None
        else {
            "candidate": round(float(np.mean(true_new)), 5),
            "static_rule": round(float(np.mean(true_rules)), 5),
            "logging_policy": round(float(np.mean(true_logging)), 5),
            "oracle": round(float(np.mean(true_best)), 5),
        },
        "promote": promote(est_new, max(live_value, est_rules.dr)),
    }
    return policy, report


def real_traffic(data: Path, seed: int, version: str) -> tuple[fx.FxSpreadForecaster, dict]:
    """Exported decisions and spreads; refuses to train on too little of either."""
    pairs, spreads = load_spreads(data)
    log = load_decisions(data)
    for name, found, needed in (
        ("decisions", len(log["actions"]), MIN_REAL_DECISIONS),
        ("spreads", len(spreads), MIN_REAL_SPREADS),
    ):
        if found < needed:
            raise ValueError(f"{found} {name} in {data}; at least {needed} are needed to train")
    return fit_forecaster(pairs, spreads, seed, version), log


def run(
    rows: int = 20000,
    out_dir: Path = Path("models"),
    seed: int = 7,
    epochs: int = 30,
    config: TrainConfig | None = None,
    mlflow_uri: str | None = None,
    data: Path | None = None,
) -> dict:
    stamp = f"{datetime.now(UTC):%Y%m%d%H%M%S}"
    if data is None:
        forecaster = train_forecaster(rows // 2, seed + 10, version=f"fx-{stamp}")
        log = log_traffic(rows, seed, forecaster)
    else:
        forecaster, log = real_traffic(data, seed, f"fx-{stamp}")
    cfg = config or TrainConfig(epochs=epochs, seed=seed)
    policy, report = fit_and_evaluate(log, cfg, version=f"bandit-{stamp}")
    report["data"] = "simulator" if data is None else "real traffic"
    report["trained_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    report["fx_forecaster"] = {"version": forecaster.version, **forecaster.metrics}
    policy.metadata = {"report": report, "fx_version": forecaster.version}

    out_dir.mkdir(parents=True, exist_ok=True)
    policy.save(out_dir / "policy.npz")
    export_onnx(policy, out_dir / "policy.onnx")
    forecaster.save(out_dir / "fx_forecaster.joblib")
    (out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    if mlflow_uri:
        from app.registry import log_and_register

        report["mlflow"] = log_and_register(out_dir, report, mlflow_uri)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path, default=Path("models"))
    parser.add_argument("--mlflow-uri", default=None, help="MLflow tracking URI to register in")
    parser.add_argument("--data", type=Path, default=None, help="Parquet from app.dataset")
    args = parser.parse_args(argv)
    report = run(
        args.rows, args.out, args.seed, args.epochs, mlflow_uri=args.mlflow_uri, data=args.data
    )
    print(json.dumps(report, indent=2))
    return 0  # a model that the gate refused is a result too; "promote" says which it was


if __name__ == "__main__":
    raise SystemExit(main())
