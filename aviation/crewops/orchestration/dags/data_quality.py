"""Data quality check: event contracts load, the labelled NOTAM set is well formed, and the lake has today's files.

The three checks run in parallel and a summary task fails the run if any check failed.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from _compat import DAG, BashOperator, PythonOperator, default_args


def check_contracts(**_: Any) -> int:
    from crewops.common import contracts

    names = contracts.topics()
    for topic in names:
        contracts.validator(topic)  # raises on a broken schema
    if not names:
        raise ValueError("no event contracts found")
    return len(names)


def check_notam_labels(path: str | None = None, **_: Any) -> int:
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


def summarise(**_: Any) -> str:
    return "all data quality checks passed"


with DAG(
    dag_id="crewops_data_quality",
    schedule="0 6 * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    default_args=default_args("data"),
    tags=["crewops", "data"],
) as dag:
    contracts_ok = PythonOperator(task_id="check_contracts", python_callable=check_contracts)
    labels_ok = PythonOperator(task_id="check_notam_labels", python_callable=check_notam_labels)
    lake_ok = BashOperator(task_id="check_lake_freshness",
                           bash_command='test -n "$(ls -A ${LAKE_URI:-/tmp/crewops-lake}/raw/{{ ds }} 2>/dev/null)"')
    summary = PythonOperator(task_id="summarise", python_callable=summarise)

    [contracts_ok, labels_ok, lake_ok] >> summary
