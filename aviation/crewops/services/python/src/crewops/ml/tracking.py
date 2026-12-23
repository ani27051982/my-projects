"""MLflow logging to a local file store (an mlruns folder under the git-ignored artifacts directory)."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def configure(tracking_dir: str | Path, experiment: str = "crewops-delay") -> str:
    """Point MLflow at a local folder and return the tracking URI. No network calls are made."""
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("DO_NOT_TRACK", "true")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    path = Path(tracking_dir).resolve()
    if "artifacts" in path.parts:
        raise ValueError(f"MLflow's file store cannot live under a folder named 'artifacts': {path}")
    path.mkdir(parents=True, exist_ok=True)
    uri = path.as_uri()
    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment(experiment)
    return uri


def flatten(results: dict, prefix: str = "") -> dict[str, float]:
    """Nested numeric results to MLflow metric names such as test.gnn.120.pinball."""
    out: dict[str, float] = {}
    for key, value in results.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            out.update(flatten(value, name))
        elif isinstance(value, int | float) and not isinstance(value, bool):
            out[name] = float(value)
    return out


def log_run(tracking_dir: str | Path, run_name: str, params: dict[str, Any], metrics: dict[str, float],
            artifacts: list[str | Path] | None = None, tags: dict[str, str] | None = None,
            experiment: str = "crewops-delay") -> str:
    configure(tracking_dir, experiment)
    import mlflow

    with mlflow.start_run(run_name=run_name) as run:
        mlflow.log_params({k: str(v)[:500] for k, v in params.items()})
        mlflow.log_metrics({k.replace("=", "_"): v for k, v in metrics.items()})
        for key, value in (tags or {}).items():
            mlflow.set_tag(key, value)
        for path in artifacts or []:
            p = Path(path)
            if p.is_dir():
                mlflow.log_artifacts(str(p), artifact_path=p.name)
            elif p.exists():
                mlflow.log_artifact(str(p))
        return run.info.run_id
