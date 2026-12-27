"""MLflow logging to the server named by MLFLOW_TRACKING_URI, or without one to a local file store (an mlruns folder
beside the git-ignored artifacts directory), and registration of a saved model bundle under an alias."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_local: set[str] = set()  # set_tracking_uri writes MLFLOW_TRACKING_URI too; a folder chosen here is not a server


def configure(tracking_dir: str | Path | None, experiment: str = "crewops-delay") -> str:
    """Point MLflow at the server in MLFLOW_TRACKING_URI when that is set, else at a local folder (no network calls),
    and return the tracking URI."""
    configure_env()
    import mlflow

    server = os.environ.get("MLFLOW_TRACKING_URI", "")
    if server and server not in _local:
        mlflow.set_tracking_uri(server)
        mlflow.set_experiment(experiment)
        return server
    if tracking_dir is None:
        raise ValueError("set MLFLOW_TRACKING_URI or give a local tracking folder")
    path = Path(tracking_dir).resolve()
    if "artifacts" in path.parts:
        raise ValueError(f"MLflow's file store cannot live under a folder named 'artifacts': {path}")
    path.mkdir(parents=True, exist_ok=True)
    uri = path.as_uri()
    _local.add(uri)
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


def log_run(
    tracking_dir: str | Path,
    run_name: str,
    params: dict[str, Any],
    metrics: dict[str, float],
    artifacts: list[str | Path] | None = None,
    tags: dict[str, str] | None = None,
    experiment: str = "crewops-delay",
) -> str:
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


ALIASES = ("candidate", "champion")


def _transient(exc: BaseException) -> bool:
    name = type(exc).__name__
    return isinstance(exc, ConnectionError | TimeoutError) or "Connection" in name or "Timeout" in name


def register_bundle(
    bundle_dir: str | Path,
    name: str = "delay-gnn",
    alias: str = "candidate",
    tracking_dir: str | Path | None = None,
    experiment: str = "crewops-delay",
    attempts: int = 3,
) -> dict[str, Any]:
    """Log the bundle folder as the artifacts of a new run, create a model version from it and point the alias
    at that version. MLFLOW_TRACKING_URI wins when set; otherwise the local file store at tracking_dir.
    Calls to a tracking server are retried on connection errors and timeouts."""
    from crewops.common.resilience import Retry

    bundle = Path(bundle_dir)
    if not (bundle / "bundle.json").is_file():
        raise FileNotFoundError(f"no bundle.json in {bundle}")
    if alias not in ALIASES:
        raise ValueError(f"alias must be one of {ALIASES}")
    uri = configure(tracking_dir, experiment)
    import mlflow
    from mlflow import MlflowClient
    from mlflow.exceptions import MlflowException

    meta = json.loads((bundle / "bundle.json").read_text()).get("meta", {})
    version_tag = str(meta.get("version", "unversioned"))
    retry = Retry(
        max_attempts=attempts, base_delay=1.0, max_delay=10.0, retry_on=(), retry_if=_transient, name="mlflow-register"
    )

    def log_bundle() -> tuple[str, str]:
        with mlflow.start_run(run_name=f"register-{version_tag}") as run:
            mlflow.log_artifacts(str(bundle), artifact_path="model")
            mlflow.set_tags({"model_version": version_tag, "stage": "register", "alias": alias})
            return run.info.run_id, mlflow.get_artifact_uri("model")

    run_id, source = retry.call(log_bundle)
    client = MlflowClient()

    def ensure_model() -> None:
        try:
            client.create_registered_model(name)
        except MlflowException as exc:
            if exc.error_code != "RESOURCE_ALREADY_EXISTS":
                raise

    retry.call(ensure_model)
    version = retry.call(
        client.create_model_version, name, source=source, run_id=run_id, tags={"model_version": version_tag}
    )
    retry.call(client.set_registered_model_alias, name, alias, version.version)
    return {
        "name": name,
        "version": int(version.version),
        "alias": alias,
        "model_uri": f"models:/{name}@{alias}",
        "run_id": run_id,
        "source": source,
        "model_version": version_tag,
        "tracking_uri": uri,
    }


def configure_env() -> None:
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("DO_NOT_TRACK", "true")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
