# Author: Animesh Kumar Dubey
"""Hyperparameter search with Ray Tune.

Each trial trains the network on the same logged data and is scored by the
lower bound of its doubly robust estimate, the same number the promotion gate
uses, so the search cannot pick a model that only looks good on training loss.

    python -m app.tune --rows 20000 --samples 12 --cpus 4
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import ray
from ray import tune

from app.model import TrainConfig
from app.train import fit_and_evaluate, log_traffic, real_traffic, train_forecaster

SEARCH_SPACE = {
    "lr": tune.loguniform(5e-4, 1e-2),
    "hidden": tune.choice([32, 64, 128]),
    "embed": tune.choice([16, 32]),
    "prior_precision": tune.loguniform(0.1, 10.0),
    "epochs": tune.choice([10, 20, 30]),
}


def trial(config: dict, log: dict, seed: int) -> None:
    cfg = TrainConfig(
        epochs=int(config["epochs"]),
        lr=float(config["lr"]),
        prior_precision=float(config["prior_precision"]),
        hidden=int(config["hidden"]),
        embed=int(config["embed"]),
        seed=seed,
    )
    _, report = fit_and_evaluate(log, cfg, version="tune-trial")
    est = report["offline_estimates"]["candidate"]
    tune.report({"dr_low": est["dr_low"], "dr": est["dr"], "promote": report["promote"]})


def search(
    rows: int = 20000,
    samples: int = 12,
    seed: int = 7,
    cpus: int = 2,
    space: dict | None = None,
    storage: Path | None = None,
    data: Path | None = None,
) -> dict:
    """Runs on this machine, or on a Ray cluster when RAY_ADDRESS names one."""
    if data is None:
        log = log_traffic(rows, seed, train_forecaster(rows // 2, seed + 10, version="fx-tune"))
    else:
        _, log = real_traffic(data, seed, "fx-tune")
    started_here = not ray.is_initialized()
    if started_here:
        address = os.getenv("RAY_ADDRESS")
        here = {} if address else {"num_cpus": cpus, "include_dashboard": False}
        ray.init(address=address, log_to_driver=False, **here)
    try:
        tuner = tune.Tuner(
            tune.with_resources(tune.with_parameters(trial, log=log, seed=seed), {"cpu": 1}),
            param_space=space or SEARCH_SPACE,
            tune_config=tune.TuneConfig(metric="dr_low", mode="max", num_samples=samples),
            run_config=tune.RunConfig(
                name="corridor-router-tune",
                storage_path=str((storage or Path("ray_results")).resolve()),
                verbose=0,
            ),
        )
        results = tuner.fit()
        best = results.get_best_result()
        return {
            "best_config": best.config,
            "best_dr_low": best.metrics["dr_low"],
            "best_dr": best.metrics["dr"],
            "trials": len(results),
        }
    finally:
        if started_here:
            ray.shutdown()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--cpus", type=int, default=2)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--data", type=Path, default=None, help="Parquet from app.dataset")
    parser.add_argument("--storage", type=Path, default=None, help="shared folder for a cluster")
    args = parser.parse_args(argv)
    best = search(
        args.rows, args.samples, args.seed, args.cpus, storage=args.storage, data=args.data
    )
    print(json.dumps(best, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
