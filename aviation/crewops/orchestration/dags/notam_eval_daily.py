"""Airflow DAG, daily NOTAM evaluation: make sure the labelled set exists, score the configured backend, check the F1 gate.

With LLM_MODEL unset the backend is the rule-based stand-in, not a language model.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import datetime

from _compat import DAG, default_args, python_task


def ensure_labels(path: str | None = None) -> str:
    from pathlib import Path

    from crewops.data.notam_gen import generate, write_jsonl
    from crewops.notam.cli import default_data

    target = Path(path) if path else default_data()
    if not target.exists():
        write_jsonl(generate(300, 7), target)
    return str(target)


def run_eval(data: str | None = None, out: str | None = None, ds: str = "manual") -> str:
    from pathlib import Path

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


def check_gate(result_path: str) -> float:
    import json
    from pathlib import Path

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
    labels = python_task("ensure_labelled_set", ensure_labels)
    evaluate_task = python_task("evaluate_notam_parser", run_eval, op_kwargs={"ds": "{{ ds }}"})
    # No retry: the same file gives the same verdict.
    gate = python_task("check_f1_gate", check_gate, retries=0,
                       op_kwargs={"result_path": "{{ ti.xcom_pull(task_ids='evaluate_notam_parser') }}"})

    labels >> evaluate_task >> gate
