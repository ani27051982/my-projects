"""Daily NOTAM evaluation: make sure the labelled set exists, score the configured backend, check the F1 gate.

With LLM_MODEL unset the backend is the rule-based stand-in, not a language model.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from _compat import DAG, PythonOperator, default_args


def ensure_labels(path: str | None = None, **_: Any) -> str:
    from crewops.data.notam_gen import generate, write_jsonl
    from crewops.notam.cli import default_data

    target = Path(path) if path else default_data()
    if not target.exists():
        write_jsonl(generate(300, 7), target)
    return str(target)


def run_eval(data: str | None = None, out: str | None = None, ds: str = "manual", **_: Any) -> str:
    from crewops.common.config import Settings
    from crewops.data.notam_gen import read_jsonl
    from crewops.notam.cli import default_data, default_results
    from crewops.notam.evaluate import evaluate, write
    from crewops.notam.llm import make_backend

    settings = Settings()
    result = evaluate(read_jsonl(Path(data) if data else default_data()), make_backend(settings),
                      settings.prompt_version, settings.confidence_min)
    result["run_date"] = ds
    target = Path(out) if out else default_results().with_name(f"notam-eval-{ds}.json")
    return str(write(result, target))


def check_gate(result_path: str, **_: Any) -> float:
    result = json.loads(Path(result_path).read_text())
    f1 = float(result["field_f1"]["f1"])
    if f1 < float(result["f1_gate"]):
        raise ValueError(f"NOTAM field F1 {f1:.3f} is under the gate {result['f1_gate']}")
    return f1


with DAG(
    dag_id="crewops_notam_eval_daily",
    schedule="30 3 * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    default_args=default_args("llm"),
    tags=["crewops", "llm"],
) as dag:
    labels = PythonOperator(task_id="ensure_labelled_set", python_callable=ensure_labels)
    evaluate_task = PythonOperator(task_id="evaluate_notam_parser", python_callable=run_eval,
                                   op_kwargs={"ds": "{{ ds }}"})
    gate = PythonOperator(task_id="check_f1_gate", python_callable=check_gate,
                          op_kwargs={"result_path": "{{ ti.xcom_pull(task_ids='evaluate_notam_parser') }}"})

    labels >> evaluate_task >> gate
