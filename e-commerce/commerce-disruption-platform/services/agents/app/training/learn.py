# Author: Animesh Kumar Dubey
"""Learn from closed cases: train new risk and forecast models and keep them only if better.

    python -m app.training.learn --tracking-uri http://localhost:5050

The API's view ``commerce.training_example`` holds one row per decided investigation, with the
figures the models saw, the approver's decision and, once the case is closed, what really
happened. For each model this command

1. adds the reviewed cases to the synthetic starter data, with more weight per row,
2. trains a candidate without the newest quarter of the closed cases,
3. compares it on that quarter with the model in use (the ``champion`` in MLflow, or the built-in
   baseline), and checks on fresh synthetic data that it still beats a plain guess,
4. registers it, and makes it the champion only when it is clearly better.

Services use the champion with ``RISK_MODEL_URI=models:/commerce-risk-model@champion`` and
``FORECAST_MODEL_URI=models:/commerce-forecast-model@champion`` from their next start.

What counts as harm for the risk model: a delivery delay of a day or more, or a stockout within
two days. For a case without an outcome yet, an approved recovery action counts as weak evidence
of harm, and a rejection or a hold as weak evidence against it. Such a case only teaches; real
outcomes alone judge the models.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.metrics import brier_score_loss, mean_pinball_loss

from app.forecast import (
    HORIZON_HOURS,
    QUANTILES,
    TARGETS,
    Forecaster,
    ForecastFeatures,
    QuantileModels,
    generate_synthetic_forecast_data,
)
from app.risk import (
    RiskFeatures,
    RiskScorer,
    build_risk_pipeline,
    generate_synthetic_risk_data,
)

RISK_MODEL = "commerce-risk-model"
FORECAST_MODEL = "commerce-forecast-model"
EXPERIMENT = "commerce-learning"
MIN_REVIEWED = 40  # Closed cases, so at least ten judge.
REVIEWED_SHARE = 0.5  # Reviewed cases together weigh as much as this share of all training data.
WEAK_LABEL_WEIGHT = 0.3
MUST_IMPROVE = 0.02  # A candidate must cut the error on real outcomes by 2 percent.
QUERY = """
    SELECT result, decision, action_type, stockout_hours, delay_hours
    FROM commerce.training_example ORDER BY recorded_at, decided_at
"""


@dataclass(frozen=True)
class Reviewed:
    """Rows from reviewed cases in the order their outcomes became known, undecided ones last.

    In this order new cases only ever join at the end. So the newest quarter never holds an outcome
    that the model in use has learned from.
    """

    features: np.ndarray
    targets: np.ndarray
    weights: np.ndarray

    def __len__(self) -> int:
        return len(self.targets)

    @property
    def closed(self) -> np.ndarray:
        """Positions of the rows with a real outcome."""
        return np.flatnonzero(self.weights == 1.0)

    def split(self) -> tuple[Reviewed, Reviewed]:
        """The newest quarter of the closed cases judges, and everything else teaches."""
        newest = self.closed[-max(len(self.closed) // 4, 1) :]
        parts = (np.setdiff1d(np.arange(len(self)), newest), newest)
        return tuple(  # type: ignore[return-value]
            Reviewed(self.features[p], self.targets[p], self.weights[p]) for p in parts
        )


def _tool_features(result: Any, tool: str) -> dict[str, float] | None:
    """The inputs of the last run of a tool in one investigation."""
    analysis = json.loads(result) if isinstance(result, str) else result
    runs = [run for run in analysis.get("tool_runs", []) if run.get("tool") == tool]
    return runs[-1]["features"] if runs else None


def _reviewed(rows: list[tuple[list[float], Any, float]], width: int, shape: tuple) -> Reviewed:
    if not rows:
        return Reviewed(np.empty((0, width)), np.empty((0, *shape)), np.empty(0))
    features, targets, weights = zip(*rows, strict=True)
    return Reviewed(np.asarray(features), np.asarray(targets), np.asarray(weights))


def risk_rows(examples: Iterable[Sequence[Any]]) -> Reviewed:
    rows = []
    for result, decision, action, stockout, delay in examples:
        features = _tool_features(result, "risk_score")
        if features is None:
            continue
        if delay is not None:
            harm = delay >= 24 or (stockout is not None and stockout <= 48)
            weight = 1.0
        else:
            harm = decision == "APPROVED" and action != "hold_for_review"
            weight = WEAK_LABEL_WEIGHT
        rows.append((RiskFeatures.from_given(features).as_vector(), int(harm), weight))
    return _reviewed(rows, 5, ())


def forecast_rows(examples: Iterable[Sequence[Any]]) -> Reviewed:
    """Only closed cases teach the forecaster. No stockout time means that stock never ran out."""
    rows = []
    for result, _decision, _action, stockout, delay in examples:
        features = _tool_features(result, "forecast")
        if features is None or delay is None:
            continue
        hours = HORIZON_HOURS if stockout is None else min(stockout, HORIZON_HOURS)
        rows.append((ForecastFeatures(**features).as_vector(), (hours, delay), 1.0))
    return _reviewed(rows, 8, (2,))


def _with_starter(
    starter: tuple[np.ndarray, np.ndarray], reviewed: Reviewed
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    features, targets = starter
    scale = REVIEWED_SHARE / (1 - REVIEWED_SHARE) * len(targets) / max(reviewed.weights.sum(), 1e-9)
    return (
        np.concatenate([features, reviewed.features]),
        np.concatenate([targets, reviewed.targets]),
        np.concatenate([np.ones(len(targets)), reviewed.weights * scale]),
    )


def risk_error(model: Any, features: np.ndarray, targets: np.ndarray, weights: np.ndarray) -> float:
    probabilities = model.predict_proba(features)[:, 1]
    return float(brier_score_loss(targets, probabilities, sample_weight=weights, pos_label=1))


def forecast_error(
    model: Any, features: np.ndarray, targets: np.ndarray, weights: np.ndarray
) -> float:
    """Mean pinball loss over both targets and all quantiles, in hours."""
    predicted = model.predict(features)
    losses = [
        mean_pinball_loss(
            targets[:, column],
            predicted[:, column * len(QUANTILES) + index],
            alpha=quantile,
            sample_weight=weights,
        )
        for column in range(len(TARGETS))
        for index, quantile in enumerate(QUANTILES)
    ]
    return float(np.mean(losses))


class Guess:
    """Always the same answer, the best one without looking at the case."""

    def __init__(self, targets: np.ndarray) -> None:
        quantiles = np.quantile(targets, QUANTILES, axis=0)  # one row per quantile
        self._chance = float(np.mean(targets))
        self._row = quantiles.T.reshape(-1)

    def predict_proba(self, matrix: np.ndarray) -> np.ndarray:
        return np.tile([1 - self._chance, self._chance], (len(matrix), 1))

    def predict(self, matrix: np.ndarray) -> np.ndarray:
        return np.tile(self._row, (len(matrix), 1))


@dataclass(frozen=True)
class Lesson:
    """What differs between the two models."""

    name: str
    rows: Callable[[Iterable[Sequence[Any]]], Reviewed]
    starter: Callable[[int, int], tuple[np.ndarray, np.ndarray]]
    train: Callable[[np.ndarray, np.ndarray, np.ndarray], Any]
    baseline: Callable[[], Any]
    error: Callable[[Any, np.ndarray, np.ndarray, np.ndarray], float]


LESSONS = (
    Lesson(
        RISK_MODEL,
        risk_rows,
        generate_synthetic_risk_data,
        lambda x, y, w: build_risk_pipeline().fit(x, y, logisticregression__sample_weight=w),
        RiskScorer._train_synthetic_baseline,
        risk_error,
    ),
    Lesson(
        FORECAST_MODEL,
        forecast_rows,
        generate_synthetic_forecast_data,
        lambda x, y, w: QuantileModels(Forecaster.train(x, y, w)),
        lambda: QuantileModels(Forecaster().models),
        forecast_error,
    ),
)


def better(errors: dict[str, dict[str, float]]) -> bool:
    """Real outcomes decide. The starter data only shows that the training did not go wrong."""
    new, used, guess = (errors[name] for name in ("candidate", "champion", "guess"))
    return (
        new["reviewed"] <= used["reviewed"] * (1 - MUST_IMPROVE)
        and new["reviewed"] < guess["reviewed"]
        and new["starter"] < guess["starter"]
    )


def learn(lesson: Lesson, examples: list[Sequence[Any]], registry: Registry) -> dict[str, Any]:
    """One training round for one model. Returns what happened, also when nothing did."""
    reviewed = lesson.rows(examples)
    report: dict[str, Any] = {"model": lesson.name, "reviewed": len(reviewed), "promoted": False}
    if len(reviewed.closed) < MIN_REVIEWED:
        return report | {"skipped": f"needs {MIN_REVIEWED} closed cases"}
    past, newest = reviewed.split()
    candidate = lesson.train(*_with_starter(lesson.starter(2_000, 11), past))
    champion = registry.champion(lesson.name) or lesson.baseline()
    check = lesson.starter(1_000, 12)
    sets = {
        "reviewed": (newest.features, newest.targets, newest.weights),
        "starter": (*check, np.ones(len(check[1]))),
    }
    errors = {
        name: {on: lesson.error(model, *data) for on, data in sets.items()}
        for name, model in (("candidate", candidate), ("champion", champion))
    }
    errors["guess"] = {on: lesson.error(Guess(data[1]), *data) for on, data in sets.items()}
    promoted = better(errors)
    version = registry.register(lesson.name, candidate, past.features[:5], errors, promoted)
    return report | {"errors": errors, "promoted": promoted, "version": version}


class Registry:
    """The MLflow model registry; the alias ``champion`` marks the version in use."""

    def __init__(self, tracking_uri: str | None) -> None:
        import mlflow
        import mlflow.sklearn

        self._mlflow = mlflow
        if tracking_uri:
            mlflow.set_tracking_uri(tracking_uri)
        self._client = mlflow.MlflowClient()

    def champion(self, name: str) -> Any | None:
        try:
            self._client.get_model_version_by_alias(name, "champion")
        except self._mlflow.exceptions.MlflowException:
            return None  # Nothing was promoted yet.
        return self._mlflow.sklearn.load_model(f"models:/{name}@champion")

    def register(
        self,
        name: str,
        model: Any,
        example: np.ndarray,
        errors: dict[str, dict[str, float]],
        promoted: bool,
    ) -> str:
        self._mlflow.set_experiment(EXPERIMENT)
        with self._mlflow.start_run(run_name=name):
            self._mlflow.log_metrics(
                {f"{who}_{on}": e for who, values in errors.items() for on, e in values.items()}
            )
            self._mlflow.set_tag("promoted", str(promoted).lower())
            info = self._mlflow.sklearn.log_model(
                sk_model=model,
                name="model",
                input_example=example,
                registered_model_name=name,
                # These files are written and read by this project only.
                serialization_format="cloudpickle",
                code_paths=None,
            )
        version = str(info.registered_model_version)
        self._client.set_registered_model_alias(name, "candidate", version)
        if promoted:
            self._client.set_registered_model_alias(name, "champion", version)
        return version


def read_examples(database_url: str) -> list[Sequence[Any]]:
    import psycopg

    with psycopg.connect(database_url) as connection:
        return connection.execute(QUERY).fetchall()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train on closed cases and compare the models.")
    parser.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI"))
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("DATABASE_URL or --database-url is needed")
    examples = read_examples(args.database_url)
    registry = Registry(args.tracking_uri)
    for lesson in LESSONS:
        print(json.dumps(learn(lesson, examples, registry)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
