"""A small Ray Tune search over layer size, learning rate and dropout, scored on validation pinball loss only."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from crewops.ml.dataset import Dataset
from crewops.ml.train import TrainConfig, train_gnn


def default_space() -> dict[str, Any]:
    from ray import tune

    return {"hidden": tune.choice([32, 64]), "lr": tune.loguniform(5e-4, 5e-3), "dropout": tune.uniform(0.0, 0.3)}


def _trial(config: dict[str, Any], ds: Dataset, base: TrainConfig) -> dict[str, float]:  # pragma: no cover
    """One trial; it runs inside a Ray worker process, where coverage is not measured."""
    cfg = replace(base, threads=1, **config)
    _, report = train_gnn(ds, cfg)
    return {"val_pinball": float(report["best_val_pinball"]), "epochs": report["epochs_run"]}


def tune_gnn(
    ds: Dataset,
    base: TrainConfig,
    num_samples: int = 4,
    space: dict[str, Any] | None = None,
    storage_path: str | Path | None = None,
    cpus: int = 2,
) -> dict[str, Any]:
    """Run the search and return the best configuration (merged into `base`) with every trial's score."""
    os.environ.setdefault("RAY_USAGE_STATS_ENABLED", "0")
    import ray
    from ray import tune

    started_here = not ray.is_initialized()
    if started_here:
        ray.init(num_cpus=cpus, include_dashboard=False, log_to_driver=False, ignore_reinit_error=True)
    try:
        storage = Path(storage_path or Path.cwd() / "ray_results").resolve()
        tuner = tune.Tuner(
            tune.with_parameters(_trial, ds=ds, base=base),
            param_space=space or default_space(),
            tune_config=tune.TuneConfig(metric="val_pinball", mode="min", num_samples=num_samples),
            run_config=tune.RunConfig(storage_path=str(storage), name="delay-gnn-tune", verbose=0),
        )
        grid = tuner.fit()
        best = grid.get_best_result()
        trials = [{"config": r.config, "val_pinball": r.metrics.get("val_pinball")} for r in grid if r.metrics]
        return {
            "best_config": best.config,
            "best_val_pinball": best.metrics["val_pinball"],
            "trials": trials,
            "train_config": replace(base, **best.config),
        }
    finally:
        if started_here:
            ray.shutdown()
