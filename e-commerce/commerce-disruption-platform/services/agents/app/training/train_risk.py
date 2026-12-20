# Author: Animesh Kumar Dubey
"""Train the risk model on synthetic data, log it to MLflow and optionally register it.

    python -m app.training.train_risk --tracking-uri http://localhost:5050 --register

The run logs parameters, held-out metrics (ROC AUC, Brier score, log loss) and the sklearn
pipeline with a signature and an input example. With ``--register`` the model is registered as
``commerce-risk-model``; serve it by setting ``RISK_MODEL_URI=models:/commerce-risk-model/<n>``.
MLflow is imported lazily, so it is only needed when this command runs.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

import numpy as np
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.model_selection import train_test_split

from app.risk import RISK_FEATURE_NAMES, build_risk_pipeline, generate_synthetic_risk_data

REGISTERED_MODEL_NAME = "commerce-risk-model"
DEFAULT_EXPERIMENT = "commerce-risk"


def _mlflow():
    import mlflow
    import mlflow.sklearn
    from mlflow.models import infer_signature

    return mlflow, mlflow.sklearn, infer_signature


def train_and_log(
    tracking_uri: str | None,
    *,
    register: bool = False,
    experiment: str = DEFAULT_EXPERIMENT,
    model_name: str = REGISTERED_MODEL_NAME,
    rows: int = 5_000,
    seed: int = 20_261_220,
    test_size: float = 0.25,
    mlflow_modules: tuple[Any, Any, Any] | None = None,
) -> dict[str, Any]:
    """Fit on a training split, evaluate on the held-out split and log everything."""
    mlflow, mlflow_sklearn, infer_signature = mlflow_modules or _mlflow()
    matrix, labels = generate_synthetic_risk_data(rows, seed)
    x_train, x_test, y_train, y_test = train_test_split(
        matrix, labels, test_size=test_size, random_state=seed, stratify=labels
    )
    model = build_risk_pipeline().fit(x_train, y_train)
    probabilities = model.predict_proba(x_test)[:, 1]
    metrics = {
        "roc_auc": float(roc_auc_score(y_test, probabilities)),
        "brier_score": float(brier_score_loss(y_test, probabilities)),
        "log_loss": float(log_loss(y_test, probabilities)),
        "positive_rate_test": float(np.mean(y_test)),
    }
    params = {
        "model": "StandardScaler+LogisticRegression",
        "max_iter": 500,
        "rows": rows,
        "seed": seed,
        "test_size": test_size,
        "features": ",".join(RISK_FEATURE_NAMES),
        "data": "synthetic",
    }
    if tracking_uri:
        mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment)
    example = x_train[:5]
    signature = infer_signature(example, model.predict_proba(example))
    with mlflow.start_run() as run:
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        info = mlflow_sklearn.log_model(
            sk_model=model,
            name="model",
            signature=signature,
            input_example=example,
            pyfunc_predict_fn="predict_proba",
            registered_model_name=model_name if register else None,
        )
    version = getattr(info, "registered_model_version", None) if register else None
    return {
        "run_id": run.info.run_id,
        "model_uri": info.model_uri,
        "registered_model": model_name if register else None,
        "registered_version": str(version) if version is not None else None,
        "metrics": metrics,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train and log the commerce risk model.")
    parser.add_argument("--tracking-uri", default=None, help="MLflow tracking URI.")
    parser.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    parser.add_argument(
        "--register", action="store_true", help=f"Register as {REGISTERED_MODEL_NAME}."
    )
    parser.add_argument("--model-name", default=REGISTERED_MODEL_NAME)
    parser.add_argument("--rows", type=int, default=5_000)
    args = parser.parse_args(argv)
    result = train_and_log(
        args.tracking_uri,
        register=args.register,
        experiment=args.experiment,
        model_name=args.model_name,
        rows=args.rows,
    )
    metrics = ", ".join(f"{name}={value:.4f}" for name, value in result["metrics"].items())
    print(f"run {result['run_id']}: {metrics}")
    if result["registered_version"]:
        print(f"registered models:/{result['registered_model']}/{result['registered_version']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
