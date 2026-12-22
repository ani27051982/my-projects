"""Train, check and export the additive risk model. Author: Animesh Kumar Dubey.

    python -m ai_risk.train --out models

The data comes from synthetic.py, so the numbers show that the method and the checks work, not
how good the model is on real exams. Needs the `ml` extra. Serving needs NumPy only.
"""

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import torch
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from torch import nn

from ai_risk import evaluation as ev
from ai_risk.evaluation import Arrays, Dataset, Scored, ScoreFn
from ai_risk.features import FEATURES, feature_matrix
from ai_risk.model import AdditiveModel, RulesModel
from ai_risk.model_card import render_model_card
from ai_risk.synthetic import simulate

UPPER = np.array([feature.upper for feature in FEATURES])
GRID = np.linspace(0.0, 1.0, 129) ** 2  # finer near 0, where most students are

# Eye movement, background speech and typing rhythm often have a harmless cause, such as a
# disability or a shared home. The most each can add to the log-odds is limited, so none of them
# can ask for a review on its own. The values were chosen on simulation seeds 101 to 103 by looking
# at false-positive rates for students with a disability; higher limits caught a little more but
# flagged those students about twice as often as others.
LIMITS = {"gaze_away_share": 1.0, "voice_share": 2.0, "typing_rhythm_shift": 0.5}
STRONG_LIMIT = 6.0  # no single measurement, however extreme, makes the score certain


class AdditiveNet(nn.Module):
    """One small network per feature, each non-decreasing and exactly 0 at 0.

    The networks are kept side by side in tensors shaped (features, hidden). Weights go through
    softplus, which keeps them positive, and that is what makes every curve non-decreasing.
    """

    def __init__(self, hidden: int = 8) -> None:
        super().__init__()
        size = (len(FEATURES), hidden)
        self.steepness = nn.Parameter(1.5 + 0.3 * torch.randn(size))
        self.position = nn.Parameter(-torch.linspace(0, 4, hidden).repeat(len(FEATURES), 1))
        self.height = nn.Parameter(torch.full(size, -1.0))
        self.bias = nn.Parameter(torch.tensor(-3.0))
        limits = [LIMITS.get(feature.name, STRONG_LIMIT) for feature in FEATURES]
        self.register_buffer("limit", torch.tensor(limits))

    def curves(self, x: torch.Tensor) -> torch.Tensor:
        """`x` holds features scaled to 0..1, shaped (rows, features)."""
        steps = torch.sigmoid(
            3 * nn.functional.softplus(self.steepness) * x.unsqueeze(-1) + self.position
        ) - torch.sigmoid(self.position)
        raised = (nn.functional.softplus(self.height) * steps).sum(-1)
        return self.limit * (1 - torch.exp(-raised / self.limit))

    def forward(self, x: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        return self.bias + (self.curves(x) * mask).sum(-1)


def scaled(values: np.ndarray) -> np.ndarray:
    return np.minimum(values / UPPER, 1.0)


def _tensors(values: np.ndarray, mask: np.ndarray) -> tuple[torch.Tensor, torch.Tensor]:
    return (
        torch.as_tensor(scaled(values), dtype=torch.float32),
        torch.as_tensor(mask, dtype=torch.float32),
    )


def fit_additive(
    values: np.ndarray, mask: np.ndarray, label: np.ndarray, seed: int, epochs: int
) -> AdditiveNet:
    torch.manual_seed(seed)
    net = AdditiveNet()
    optimizer = torch.optim.Adam(net.parameters(), lr=0.02)
    x, m = _tensors(values, mask)
    y = torch.as_tensor(label, dtype=torch.float32)
    for _ in range(epochs):
        for rows in torch.randperm(len(x)).split(512):
            loss = nn.functional.binary_cross_entropy_with_logits(net(x[rows], m[rows]), y[rows])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
    return net.eval()


def fit_calibration(log_odds: np.ndarray, label: np.ndarray) -> tuple[float, float]:
    """Platt scaling: a slope and an intercept that turn log-odds into honest probabilities."""
    platt = LogisticRegression(max_iter=1000).fit(log_odds[:, None], label)
    slope = float(platt.coef_[0, 0])
    if slope <= 0:
        raise ValueError("the model ranks sessions the wrong way round")
    return slope, float(platt.intercept_[0])


def export_tables(net: AdditiveNet, slope: float, intercept: float) -> dict[str, Any]:
    """Turn the network into the lookup tables that model.py reads."""
    with torch.no_grad():
        grid = torch.as_tensor(GRID, dtype=torch.float32)[:, None].expand(-1, len(FEATURES))
        curves = net.curves(grid).numpy().astype(float)
    curves = np.maximum.accumulate(np.round(curves, 6), axis=0)
    features = [
        {
            "name": feature.name,
            "grid": np.round(GRID * feature.upper, 8).tolist(),
            "values": curves[:, i].tolist(),
        }
        for i, feature in enumerate(FEATURES)
    ]
    tables = {
        "bias": round(float(net.bias.detach()), 6),
        "calibration": {"slope": round(slope, 6), "intercept": round(intercept, 6)},
        "features": features,
    }
    digest = hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()[:8]
    return {"version": f"additive-1.0.0-{digest}", **tables}


def _without_light_correction(totals: Arrays) -> Arrays:
    return {**totals, "low_light_seconds": np.zeros_like(totals["low_light_seconds"])}


def _probability(log_odds: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-log_odds))


def _calibrated(raw: ScoreFn, calibration: Dataset) -> tuple[ScoreFn, tuple[float, float]]:
    slope, intercept = fit_calibration(
        raw(calibration.totals, calibration.active), calibration.label
    )
    return lambda t, a: _probability(intercept + slope * raw(t, a)), (slope, intercept)


def _baseline_scores(train: Dataset, seed: int) -> dict[str, ScoreFn]:
    """Log-odds of the two comparison models, trained on the same corrected features."""
    values, mask = feature_matrix(train.totals, train.active)
    logistic = LogisticRegression(max_iter=1000).fit(scaled(values), train.label)
    boosting = HistGradientBoostingClassifier(random_state=seed, learning_rate=0.06).fit(
        np.where(mask, values, np.nan), train.label
    )

    def logistic_score(totals: Arrays, active: Arrays) -> np.ndarray:
        x, _ = feature_matrix(totals, active)
        return logistic.intercept_[0] + scaled(x) @ logistic.coef_[0]

    def boosting_score(totals: Arrays, active: Arrays) -> np.ndarray:
        x, m = feature_matrix(totals, active)
        flat = np.where(m, x, np.nan).reshape(-1, len(FEATURES))
        return boosting.decision_function(flat).reshape(x.shape[:-1])

    return {"logistic_regression": logistic_score, "gradient_boosting": boosting_score}


def _train_additive(
    train: Dataset, calibration: Dataset, seed: int, epochs: int, corrected: bool = True
) -> tuple[AdditiveNet, dict[str, Any], ScoreFn]:
    """Fit, calibrate and export one additive model. Returns its table-based score function."""

    def features(totals: Arrays, active: Arrays) -> tuple[np.ndarray, np.ndarray]:
        return feature_matrix(totals if corrected else _without_light_correction(totals), active)

    net = fit_additive(*features(train.totals, train.active), train.label, seed, epochs)

    def log_odds(totals: Arrays, active: Arrays) -> np.ndarray:
        with torch.no_grad():
            return net(*_tensors(*features(totals, active))).numpy().astype(float)

    _, (slope, intercept) = _calibrated(log_odds, calibration)
    exported = export_tables(net, slope, intercept)
    tables = AdditiveModel.from_json(json.dumps({**exported, "threshold": 0.5}))

    def score(totals: Arrays, active: Arrays) -> np.ndarray:
        return tables.score(totals if corrected else _without_light_correction(totals), active)

    return net, exported, score


def _table_error(net: AdditiveNet, model: dict[str, Any], score: ScoreFn, data: Dataset) -> float:
    """Largest difference in probability between the served tables and the network."""
    with torch.no_grad():
        raw = net(*_tensors(*feature_matrix(data.totals, data.active))).numpy().astype(float)
    line = model["calibration"]
    expected = _probability(line["intercept"] + line["slope"] * raw)
    return float(np.abs(expected - score(data.totals, data.active)).max())


def train_and_evaluate(
    train: Dataset,
    calibration: Dataset,
    test: Dataset,
    seed: int = 2026,
    epochs: int = 40,
    bootstrap_rounds: int = 200,
    data_note: str = "synthetic",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the model file and the report. The caller decides with `release_gate`."""
    torch.set_num_threads(1)  # as fast for tensors this small, and repeatable
    net, model, additive = _train_additive(train, calibration, seed, epochs)
    _, _, uncorrected = _train_additive(train, calibration, seed, epochs, corrected=False)
    scores: dict[str, ScoreFn] = {
        "additive": additive,
        "rules": RulesModel().uncapped,  # capped at 1, most long exams would tie
        **{
            name: _calibrated(raw, calibration)[0]
            for name, raw in _baseline_scores(train, seed).items()
        },
        "additive_without_light_correction": uncorrected,
    }

    models: dict[str, Any] = {}
    tested: dict[str, Scored] = {}
    for name, score in scores.items():
        threshold = ev.choose_threshold(calibration.highest_score(score), calibration.label)
        highest, final = test.highest_score(score), score(test.totals, test.active)
        tested[name] = Scored(test.label, final, highest.round(4) >= threshold)
        models[name] = {
            "threshold": threshold,
            **ev.metrics_with_intervals(tested[name], seed, bootstrap_rounds),
        }
        if name == "rules":
            shipped = highest.round(4) >= RulesModel().threshold
            models[name]["at_own_threshold"] = {
                "threshold": RulesModel().threshold,
                "fpr": round(float(shipped[~test.label].mean()), 4),
                "recall": round(float(shipped[test.label].mean()), 4),
            }
        if name == "additive":
            at_end = (final.round(4) >= threshold) & (
                test.totals["observed_seconds"] >= ev.MIN_OBSERVED_SECONDS
            )
            models[name]["fpr_at_end_only"] = round(float(at_end[~test.label].mean()), 4)

    groups = ev.group_table(tested["additive"], test.groups)
    uncorrected_groups = ev.group_table(tested["additive_without_light_correction"], test.groups)
    report = {
        "model_version": model["version"],
        "data": data_note,
        "seed": seed,
        "sessions": {
            name: {"total": len(d.label), "violations": int(d.label.sum())}
            for name, d in (("train", train), ("calibration", calibration), ("test", test))
        },
        "limits": {
            "target_fpr": ev.TARGET_FPR,
            "fpr_tolerance": ev.FPR_TOLERANCE,
            "max_group_fpr_gap": ev.MAX_GROUP_FPR_GAP,
            "max_ece": ev.MAX_ECE,
            "max_table_error": ev.MAX_TABLE_ERROR,
        },
        "table_error": round(_table_error(net, model, additive, test), 6),
        "models": models,
        "groups": groups,
        "fpr_gaps": ev.fpr_gaps(groups),
        "without_light_correction": {
            "groups": uncorrected_groups,
            "fpr_gaps": ev.fpr_gaps(uncorrected_groups),
        },
        "behaviours": behaviour_table(tested["additive"], test),
    }
    model["threshold"] = models["additive"]["threshold"]
    model["evaluation"] = {
        "data": data_note,
        "test_sessions": len(test.label),
        **{
            name: models["additive"][name]
            for name in ("auprc", "roc_auc", "recall", "fpr", "brier", "ece")
        },
        "rules_auprc": models["rules"]["auprc"]["value"],
        "max_group_fpr_gap": max(report["fpr_gaps"].values(), default=None),
    }
    return model, report


def behaviour_table(scored: Scored, data: Dataset) -> dict[str, Any]:
    """Share flagged for each simulated behaviour. Empty for real data, which has none."""
    if data.behaviour is None:
        return {}
    return {
        str(name): {
            "violation": bool(data.label[data.behaviour == name][0]),
            "flagged": ev.rate_with_interval(scored.flagged[data.behaviour == name]),
        }
        for name in np.unique(data.behaviour)
    }


def log_to_mlflow(uri: str, report: Mapping[str, Any], out: Path) -> str:
    """Record the run in an MLflow store, by default a SQLite file. Needs the `mlops` extra."""
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    import mlflow

    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment("exam-risk-additive")
    with mlflow.start_run(run_name=report["model_version"]) as run:
        mlflow.log_params({"seed": report["seed"], "data": report["data"], **report["limits"]})
        for model, metrics in report["models"].items():
            for name in ("auprc", "roc_auc", "recall", "fpr", "brier", "ece"):
                mlflow.log_metric(f"{model}.{name}", metrics[name]["value"])
        mlflow.log_dict(dict(report), "report.json")
        mlflow.log_text((out / "MODEL_CARD.md").read_text(encoding="utf-8"), "MODEL_CARD.md")
    return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train the additive exam risk model")
    parser.add_argument("--out", type=Path, default=Path("models"))
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--sessions", type=int, default=24000, help="training sessions")
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--bootstrap", type=int, default=200)
    parser.add_argument(
        "--mlflow", nargs="?", const="sqlite:///mlflow.db", metavar="URI", help="log to MLflow"
    )
    args = parser.parse_args(argv)

    sizes = (args.sessions, args.sessions, args.sessions)
    train, calibration, test = (
        Dataset.from_synthetic(simulate(size, seed))
        for size, seed in zip(
            sizes, np.random.SeedSequence(args.seed).generate_state(3), strict=True
        )
    )
    model, report = train_and_evaluate(
        train, calibration, test, args.seed, args.epochs, args.bootstrap
    )
    summary = {
        name: m["value"] for name, m in report["models"]["additive"].items() if isinstance(m, dict)
    }
    print(json.dumps({"version": report["model_version"], **summary}, indent=2))
    failures = ev.release_gate(report)
    if failures:
        print("Not released:\n- " + "\n- ".join(failures), file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "risk_model.json").write_text(json.dumps(model) + "\n", encoding="utf-8")
    (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (args.out / "MODEL_CARD.md").write_text(render_model_card(report), encoding="utf-8")
    if args.mlflow:
        print("MLflow run", log_to_mlflow(args.mlflow, report, args.out))
    print(f"Released {report['model_version']} to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
