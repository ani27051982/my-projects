# Author: Animesh Kumar Dubey
"""Train the stockout and delay forecaster on synthetic data and log it to MLflow.

    python -m app.training.train_forecast --tracking-uri http://localhost:5050

Logs parameters, held-out metrics per target (P50 mean absolute error, pinball loss per
quantile and the share of actuals inside the P10 to P90 band) and the two P50 regressors with
signatures. The service itself trains the same baseline in-process; this run is for tracking
and comparison. MLflow is imported lazily.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

import numpy as np
from sklearn.metrics import mean_pinball_loss
from sklearn.model_selection import train_test_split

from app.forecast import (
    FORECAST_FEATURE_NAMES,
    QUANTILES,
    TARGETS,
    Forecaster,
    derive_features,
    generate_synthetic_forecast_data,
)

DEFAULT_EXPERIMENT = "commerce-forecast"
# MLflow serializes with skops, which asks for tree internals of HistGradientBoosting models
# to be trusted explicitly. These files are produced by this trainer, never uploaded.
TRUSTED_TYPES = ["sklearn.ensemble._hist_gradient_boosting.predictor.TreePredictor"]


def _mlflow():
    import mlflow
    import mlflow.sklearn
    from mlflow.models import infer_signature

    return mlflow, mlflow.sklearn, infer_signature


def train_and_log(
    tracking_uri: str | None,
    *,
    experiment: str = DEFAULT_EXPERIMENT,
    rows: int = 4_000,
    seed: int = 20_261_221,
    mlflow_modules: tuple[Any, Any, Any] | None = None,
) -> dict[str, Any]:
    mlflow, mlflow_sklearn, infer_signature = mlflow_modules or _mlflow()
    matrix, targets = generate_synthetic_forecast_data(rows, seed)
    x_train, x_test, y_train, y_test = train_test_split(
        matrix, targets, test_size=0.25, random_state=seed
    )
    forecaster = Forecaster(Forecaster.train(x_train, y_train))
    predictions = forecaster.predict_matrix(x_test)
    metrics: dict[str, float] = {}
    for column, target in enumerate(TARGETS):
        actual, predicted = y_test[:, column], predictions[target]
        metrics[f"{target}_p50_mae"] = float(np.mean(np.abs(predicted[:, 1] - actual)))
        for index, quantile in enumerate(QUANTILES):
            metrics[f"{target}_pinball_p{int(quantile * 100)}"] = float(
                mean_pinball_loss(actual, predicted[:, index], alpha=quantile)
            )
        inside = (actual >= predicted[:, 0]) & (actual <= predicted[:, -1])
        metrics[f"{target}_p10_p90_coverage"] = float(np.mean(inside))
    if tracking_uri:
        mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment)
    features = derive_features(x_train[:5])
    with mlflow.start_run() as run:
        mlflow.log_params(
            {
                "model": "HistGradientBoostingRegressor(quantile)",
                "quantiles": ",".join(str(q) for q in QUANTILES),
                "rows": rows,
                "seed": seed,
                "features": ",".join(FORECAST_FEATURE_NAMES),
                "data": "synthetic",
            }
        )
        mlflow.log_metrics(metrics)
        uris = {}
        for target in TARGETS:
            median = forecaster.models[target][0.5]
            info = mlflow_sklearn.log_model(
                sk_model=median,
                name=f"{target}_p50",
                signature=infer_signature(features, median.predict(features)),
                input_example=features,
                skops_trusted_types=TRUSTED_TYPES,
            )
            uris[target] = info.model_uri
    return {"run_id": run.info.run_id, "model_uris": uris, "metrics": metrics}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train and log the stockout/delay forecaster.")
    parser.add_argument("--tracking-uri", default=None, help="MLflow tracking URI.")
    parser.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    parser.add_argument("--rows", type=int, default=4_000)
    args = parser.parse_args(argv)
    result = train_and_log(args.tracking_uri, experiment=args.experiment, rows=args.rows)
    metrics = ", ".join(f"{name}={value:.3f}" for name, value in result["metrics"].items())
    print(f"run {result['run_id']}: {metrics}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
