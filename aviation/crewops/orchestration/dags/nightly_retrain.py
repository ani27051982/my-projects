"""Airflow DAG, nightly retrain: train -> backtest -> gate -> register. A model that fails the gate is never registered.

The training data is the 2013 set that ships with the package, the same every night: no loader for newer months feeds
this DAG yet, so what it checks is that the whole path works. CREWOPS_TRAIN_DATA=synthetic is a quick run.

The commands call the ml-pipeline command line (python -m crewops.ml.cli) and write under a folder named
by the run date, so a rerun of the same date rewrites the same outputs. `gate` exits non-zero when the
candidate does not beat both baselines, which stops `register`.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import datetime

from _compat import DAG, PYTHON, BashOperator, default_args

ML = f"{PYTHON} -m crewops.ml.cli"
DATA = "--data ${CREWOPS_TRAIN_DATA:-nyc}"
RUN = "${CREWOPS_ARTIFACTS:-/opt/crewops/ml/artifacts}/nightly/{{ ds }}"

with DAG(
    dag_id="crewops_nightly_retrain",
    schedule="0 2 * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args=default_args("ml"),
    tags=["crewops", "ml"],
) as dag:
    retrain = BashOperator(task_id="retrain", bash_command=f"{ML} train {DATA} --out {RUN}/delay-gnn")
    backtest = BashOperator(task_id="backtest",
                            bash_command=f"{ML} backtest {DATA} --bundle {RUN}/delay-gnn "
                                         f"--out {RUN}/backtest.json")
    # No retry: the same file gives the same verdict.
    gate = BashOperator(task_id="gate", bash_command=f"{ML} gate --results {RUN}/backtest.json", retries=0)
    register = BashOperator(task_id="register",
                            bash_command=f"{ML} register --bundle {RUN}/delay-gnn --alias candidate")

    retrain >> backtest >> gate >> register
