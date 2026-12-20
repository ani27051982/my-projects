# Author: Animesh Kumar Dubey
"""MLflow tracking and model registry, wired to the off-policy promotion gate.

Every training run is logged with its parameters, offline estimates and model
files, and registered as a new version of corridor-route-policy. A version
that passes the gate gets the alias "candidate"; one that fails is tagged and
left without an alias. A person then approves a candidate, which moves the
"champion" alias to it. Serving downloads models:/corridor-route-policy@champion
(or @candidate for shadow and canary) at start-up.

    python -m app.registry approve --version 3 --by animesh
    python -m app.registry download --alias champion --to /models
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import mlflow
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

MODEL_NAME = "corridor-route-policy"
EXPERIMENT = "corridor-router"


def _metrics(report: dict) -> dict[str, float]:
    out: dict[str, float] = {}
    for policy, est in report["offline_estimates"].items():
        for k, v in est.items():
            out[f"{policy}_{k}"] = float(v)
    for k, v in report["simulator_truth"].items():
        out[f"truth_{k}"] = float(v)
    for stage, values in report.get("calibration", {}).items():
        for k, v in values.items():
            out[f"calibration_{stage}_{k}"] = float(v)
    for k, v in report.get("fx_forecaster", {}).items():
        if isinstance(v, int | float):
            out[f"fx_{k}"] = float(v)
    out["logging_policy_value"] = float(report["logging_policy_value"])
    return out


def log_and_register(model_dir: Path, report: dict, tracking_uri: str) -> dict:
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=report["version"]) as run:
        mlflow.log_params({"rows": report["rows"], **report.get("config", {})})
        mlflow.log_metrics(_metrics(report))
        mlflow.log_artifacts(str(model_dir), artifact_path="model")
        mlflow.set_tags({"gate": "passed" if report["promote"] else "failed"})
        source = f"{run.info.artifact_uri}/model"
        run_id = run.info.run_id
    client = MlflowClient(tracking_uri=tracking_uri)
    try:
        client.create_registered_model(MODEL_NAME, description="Corridor Router route policy")
    except MlflowException:
        pass  # already registered
    version = client.create_model_version(
        MODEL_NAME,
        source=source,
        run_id=run_id,
        tags={"policy_version": report["version"], "promote": str(report["promote"]).lower()},
    )
    alias = None
    if report["promote"]:
        client.set_registered_model_alias(MODEL_NAME, "candidate", version.version)
        alias = "candidate"
    return {"run_id": run_id, "model_version": int(version.version), "alias": alias}


def approve(version: int, approver: str, tracking_uri: str) -> None:
    """Move the champion alias to a version that passed the gate."""
    client = MlflowClient(tracking_uri=tracking_uri)
    mv = client.get_model_version(MODEL_NAME, str(version))
    if mv.tags.get("promote") != "true":
        raise ValueError(f"version {version} did not pass the off-policy gate")
    client.set_model_version_tag(MODEL_NAME, str(version), "approved_by", approver)
    client.set_registered_model_alias(MODEL_NAME, "champion", str(version))


def download(alias: str, destination: Path, tracking_uri: str) -> Path:
    mlflow.set_tracking_uri(tracking_uri)
    destination.mkdir(parents=True, exist_ok=True)
    path = mlflow.artifacts.download_artifacts(
        artifact_uri=f"models:/{MODEL_NAME}@{alias}", dst_path=str(destination)
    )
    return Path(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Corridor Router model registry")
    parser.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI", ""))
    sub = parser.add_subparsers(dest="command", required=True)
    ap = sub.add_parser("approve")
    ap.add_argument("--version", type=int, required=True)
    ap.add_argument("--by", required=True)
    dl = sub.add_parser("download")
    dl.add_argument("--alias", default="champion")
    dl.add_argument("--to", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.tracking_uri:
        parser.error("set --tracking-uri or MLFLOW_TRACKING_URI")
    if args.command == "approve":
        approve(args.version, args.by, args.tracking_uri)
        print(f"version {args.version} is now the champion")
    else:
        print(download(args.alias, args.to, args.tracking_uri))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
