# Author: Animesh Kumar Dubey
"""The Airflow DAG files import without Airflow (through the fallback) and wire the expected tasks."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from crewops.common.paths import project_root

DAGS = project_root() / "orchestration" / "dags"


@pytest.fixture(scope="module")
def dags():
    sys.path.insert(0, str(DAGS))
    loaded = {}
    for path in sorted(DAGS.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"crewops_dag_{path.stem}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        loaded[module.dag.dag_id] = module
    yield loaded
    sys.path.remove(str(DAGS))


def deps(dag):
    return {t: sorted(dag.get_task(t).downstream_task_ids) for t in dag.task_ids}


def test_all_three_dags_load(dags):
    assert set(dags) == {"crewops_nightly_retrain", "crewops_notam_eval_daily", "crewops_data_quality"}
    for module in dags.values():
        assert module.dag.default_args["retries"] == 3


def test_nightly_retrain_order(dags):
    dag = dags["crewops_nightly_retrain"].dag
    assert deps(dag) == {"retrain": ["backtest"], "backtest": ["gate"], "gate": ["register"], "register": []}
    assert "{{ ds }}" in dag.get_task("retrain").kwargs["bash_command"]


def test_notam_eval_order_and_callables(dags, tmp_path):
    module = dags["crewops_notam_eval_daily"]
    assert deps(module.dag) == {
        "ensure_labelled_set": ["evaluate_notam_parser"],
        "evaluate_notam_parser": ["check_f1_gate"],
        "check_f1_gate": [],
    }
    data = module.ensure_labels(str(tmp_path / "labels.jsonl"))
    out = module.run_eval(data=data, out=str(tmp_path / "eval.json"), ds="2026-12-23")
    assert json.loads(Path(out).read_text())["run_date"] == "2026-12-23"
    assert module.check_gate(out) >= 0.9
    failing = tmp_path / "bad.json"
    failing.write_text(json.dumps({"field_f1": {"f1": 0.5}, "f1_gate": 0.9}))
    with pytest.raises(ValueError):
        module.check_gate(str(failing))


def test_data_quality_fans_in(dags, tmp_path):
    module = dags["crewops_data_quality"]
    assert sorted(module.dag.get_task("summarise").upstream_task_ids) == [
        "check_contracts",
        "check_lake_freshness",
        "check_notam_labels",
    ]
    assert module.check_contracts() >= 5
    assert module.check_notam_labels() == 300
    dup = tmp_path / "dup.jsonl"
    line = (project_root() / "ml" / "data" / "notams-300.jsonl").read_text().splitlines()[0]
    dup.write_text(line + "\n" + line + "\n")
    with pytest.raises(ValueError):
        module.check_notam_labels(str(dup))
    assert module.summarise() == "all data quality checks passed"


def test_fallback_rules():
    sys.path.insert(0, str(DAGS))
    try:
        import _compat
    finally:
        sys.path.remove(str(DAGS))
    if _compat.AIRFLOW:
        pytest.skip("real Airflow is installed")
    with pytest.raises(RuntimeError):
        _compat.FallbackOperator(task_id="orphan")
    with _compat.FallbackDAG("t") as dag:
        a, b, c = (_compat.FallbackOperator(task_id=x) for x in "abc")
        a >> [b, c]
        c << a
        with pytest.raises(ValueError):
            _compat.FallbackOperator(task_id="a")
    assert deps(dag) == {"a": ["b", "c"], "b": [], "c": []}
    _compat.alert({"task_instance": a})
    assert _compat.default_args()["retries"] == 3
