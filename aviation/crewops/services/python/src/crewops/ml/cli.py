"""ml-pipeline commands: train, tune, backtest, gate and register (run by Airflow or by hand).

python -m crewops.ml.cli train --data nyc
python -m crewops.ml.cli backtest --data nyc --out ../../ml/results/backtest-2013.json
python -m crewops.ml.cli gate --results ../../ml/results/backtest-2013.json
python -m crewops.ml.cli register --bundle ../../ml/artifacts/delay-gnn --alias candidate
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, replace
from pathlib import Path

import pandas as pd
import typer

from crewops.common import logs
from crewops.common.paths import project_root
from crewops.forecaster.bundle import ModelBundle
from crewops.ml import tracking
from crewops.ml.backtest import backtest as run_backtest
from crewops.ml.dataset import SPLITS_2013, Dataset, build_dataset
from crewops.ml.gate import promotion_gate
from crewops.ml.synthetic import synthetic_network
from crewops.ml.train import TrainConfig, train_all

log = logging.getLogger(__name__)
app = typer.Typer(help="CrewOps ML pipeline: delay GNN and baselines", no_args_is_help=True)

SYNTHETIC_SPLITS = {"train": [1], "val": [2], "calib": [3], "test": [4]}


def artifacts_dir() -> Path:
    return project_root() / "ml" / "artifacts"


def mlruns_dir() -> Path:
    # MLflow's file store refuses runs whose path has a folder named "artifacts", so this sits beside it.
    return project_root() / "ml" / "mlruns"


def load_data(data: str) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, list[int]]]:
    if data == "nyc":
        from crewops.data import nyc

        return nyc.load_legs(), nyc.load_weather(), SPLITS_2013
    if data == "synthetic":
        legs, weather = synthetic_network(days=16, tails=12, day_step=8)
        return legs, weather, SYNTHETIC_SPLITS
    raise typer.BadParameter(f"unknown data source {data!r}; use nyc or synthetic")


def make_dataset(data: str, train_fraction: float, seed: int) -> Dataset:
    legs, weather, splits = load_data(data)
    return build_dataset(legs, weather, splits, train_fraction=train_fraction, seed=seed)


def say_verdict(passed: bool, before: str = "") -> None:
    """Print the promotion gate's verdict. A failure also goes to the log store as a warning (where the collector's
    address is set), because the alert ModelGateFailed reads it there and a finished job has no metrics endpoint."""
    line = f"{before}gate {'passed' if passed else 'failed'}"
    typer.echo(line)
    otel = None if passed else logs.configure_otlp("ml-pipeline", set_global=False)
    if otel is not None:
        log.warning(line)
        otel.shutdown()


@app.command()
def train(
    data: str = typer.Option("nyc", help="nyc (real 2013 data) or synthetic"),
    out: Path = typer.Option(None, help="bundle folder (default ml/artifacts/delay-gnn)"),
    mlruns: Path = typer.Option(None, help="MLflow file store (default ml/mlruns)"),
    train_fraction: float = typer.Option(1.0, help="share of training days used"),
    max_epochs: int = typer.Option(30),
    max_minutes: float = typer.Option(8.0),
    hidden: int = typer.Option(64),
    lr: float = typer.Option(2e-3),
    dropout: float = typer.Option(0.1),
    hgb_max_rows: int = typer.Option(400_000),
    seed: int = typer.Option(0),
    tune: bool = typer.Option(False, help="run a small Ray Tune search on the validation month first"),
    tune_samples: int = typer.Option(4),
    tune_fraction: float = typer.Option(0.25),
    tune_epochs: int = typer.Option(4),
) -> None:
    """Train the graph model and both baselines, calibrate, save the bundle and log the run to MLflow."""
    started = time.perf_counter()
    out = out or artifacts_dir() / "delay-gnn"
    mlruns = mlruns or mlruns_dir()
    cfg = TrainConfig(
        max_epochs=max_epochs,
        max_minutes=max_minutes,
        hidden=hidden,
        lr=lr,
        dropout=dropout,
        hgb_max_rows=hgb_max_rows,
        seed=seed,
    )
    tune_report = None
    if tune:
        from crewops.ml.tune import tune_gnn

        tune_ds = make_dataset(data, tune_fraction, seed)
        tune_report = tune_gnn(
            tune_ds,
            replace(cfg, max_epochs=tune_epochs),
            num_samples=tune_samples,
            storage_path=artifacts_dir() / "ray_results",
        )
        cfg = replace(cfg, **tune_report["best_config"])
        typer.echo(f"tune best {tune_report['best_config']} val pinball {tune_report['best_val_pinball']:.3f}")
    ds = make_dataset(data, train_fraction, seed)
    bundle, report = train_all(ds, cfg)
    if tune_report is not None:
        bundle.meta["tune"] = {k: v for k, v in tune_report.items() if k != "train_config"}
    bundle.meta["total_train_s"] = time.perf_counter() - started
    bundle.save(out)
    (out / "history.json").write_text(json.dumps(report["gnn"]["history"], indent=2))
    run_id = tracking.log_run(
        mlruns,
        f"train-{data}",
        {**asdict(cfg), "data": data, "train_fraction": train_fraction, "tuned": tune},
        {"val_pinball_gnn": report["gnn"]["best_val_pinball"], "train_seconds": bundle.meta["total_train_s"]},
        artifacts=[out / "bundle.json", out / "history.json"],
        tags={"model_version": bundle.version, "stage": "train"},
    )
    bundle.meta["mlflow_run_id"] = run_id
    bundle.save(out)
    typer.echo(
        f"saved {bundle.version} to {out} in {bundle.meta['total_train_s']:.0f}s "
        f"(best val pinball {report['gnn']['best_val_pinball']:.3f}, mlflow run {run_id})"
    )


@app.command()
def backtest(
    data: str = typer.Option("nyc"),
    bundle_dir: Path = typer.Option(None, "--bundle"),
    out: Path = typer.Option(None, help="results JSON (default ml/results/backtest.json)"),
    mlruns: Path = typer.Option(None),
    train_fraction: float = typer.Option(1.0),
    seed: int = typer.Option(0),
) -> None:
    """Score every model on the test months (and validation and calibration for reference) and write JSON."""
    bundle_dir = bundle_dir or artifacts_dir() / "delay-gnn"
    out = out or project_root() / "ml" / "results" / "backtest.json"
    mlruns = mlruns or mlruns_dir()
    bundle = ModelBundle.load(bundle_dir)
    ds = make_dataset(data, train_fraction, seed)
    results = run_backtest(bundle, ds, splits=("test", "val", "calib"))
    results["data"] = data
    results["dataset"] = ds.meta
    results["training"] = {
        k: bundle.meta.get(k) for k in ("config", "hgb_rows", "gnn", "timings", "total_train_s", "tune", "trained_at")
    }
    results["gate"] = promotion_gate(results).to_dict()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, default=str))
    tracking.log_run(
        mlruns,
        f"backtest-{data}",
        {"model_version": bundle.version, "data": data},
        tracking.flatten({"test": {m: v["calibrated"] for m, v in results["models"].items()}}),
        artifacts=[out],
        tags={"model_version": bundle.version, "stage": "backtest"},
    )
    for model, res in results["models"].items():
        o = res["calibrated"]["overall"]
        typer.echo(
            f"{model:12s} pinball {o['pinball']:.3f}  mae_p50 {o['mae_p50']:.2f}  coverage {o['coverage_80']:.3f}"
        )
    say_verdict(results["gate"]["passed"], f"winner {results['winners'].get('overall')}; ")


@app.command()
def gate(
    results: Path = typer.Option(..., help="backtest results JSON"),
    candidate: str = typer.Option("gnn"),
    per_horizon: bool = typer.Option(True),
) -> None:
    """Exit 0 if the candidate may be promoted, 1 otherwise."""
    decision = promotion_gate(json.loads(results.read_text()), candidate=candidate, per_horizon=per_horizon)
    for reason in decision.reasons:
        typer.echo(f"- {reason}")
    say_verdict(decision.passed)
    raise typer.Exit(0 if decision.passed else 1)


@app.command()
def register(
    bundle_dir: Path = typer.Option(..., "--bundle", help="saved model bundle folder"),
    alias: str = typer.Option("candidate", help="candidate or champion"),
    name: str = typer.Option("delay-gnn", help="registered model name"),
    mlruns: Path = typer.Option(None, help="local MLflow store when MLFLOW_TRACKING_URI is unset (default ml/mlruns)"),
) -> None:
    """Register a saved bundle in MLflow as a new model version and point the alias at it."""
    try:
        result = tracking.register_bundle(bundle_dir, name=name, alias=alias, tracking_dir=mlruns or mlruns_dir())
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"register failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result))


if __name__ == "__main__":  # pragma: no cover
    app()
