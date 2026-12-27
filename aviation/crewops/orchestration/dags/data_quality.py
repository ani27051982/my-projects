"""Airflow DAG, data quality check: the event contracts load and the labelled NOTAM set is well formed.

The checks run in parallel and a summary task fails the run if any check failed.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import datetime

from _compat import DAG, default_args, python_task


def check_contracts() -> int:
    from crewops.common import contracts

    names = contracts.topics()
    for topic in names:
        contracts.validator(topic)  # raises on a broken schema
    if not names:
        raise ValueError("no event contracts found")
    return len(names)


def check_notam_labels(path: str | None = None) -> int:
    import json
    from pathlib import Path

    from crewops.notam.cli import default_data
    from crewops.notam.schema import ParsedNotam

    rows = (Path(path) if path else default_data()).read_text().splitlines()
    seen: set[str] = set()
    for line in rows:
        row = json.loads(line)
        gold = ParsedNotam.model_validate(row["gold"] | {"confidence": 1.0})
        if gold.notam_id in seen:
            raise ValueError(f"duplicate notam_id {gold.notam_id}")
        if gold.end <= gold.start:
            raise ValueError(f"{gold.notam_id}: end is not after start")
        seen.add(gold.notam_id)
    return len(rows)


def summarise() -> str:
    return "all data quality checks passed"


with DAG(
    dag_id="crewops_data_quality",
    schedule="0 6 * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    default_args=default_args("data"),
    tags=["crewops", "data"],
) as dag:
    contracts_ok = python_task("check_contracts", check_contracts)
    labels_ok = python_task("check_notam_labels", check_notam_labels)
    summary = python_task("summarise", summarise)

    [contracts_ok, labels_ok] >> summary
