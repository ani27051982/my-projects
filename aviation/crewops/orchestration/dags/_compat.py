"""Airflow imports with a tiny stand-in, so the DAG files import (and are tested) without Airflow.

With Airflow 3 or 2 installed the real classes are used. Without it, the fallback records task ids and
dependencies only; it runs nothing.

Airflow and crewops need different versions of the same libraries, so each has a virtual environment of its own (see
the airflow stage of services/python/Dockerfile). `python_task` runs a function in the crewops one; the function's
source travels there alone, so it imports all it needs itself and uses nothing from its module. Command-line tasks
start with PYTHON for the same reason.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Any

log = logging.getLogger("crewops.dags")

try:  # Airflow 3
    from airflow.providers.standard.operators.bash import BashOperator
    from airflow.providers.standard.operators.python import ExternalPythonOperator
    from airflow.sdk import DAG

    AIRFLOW = True
except ImportError:
    try:  # Airflow 2
        from airflow import DAG  # type: ignore[no-redef]
        from airflow.operators.bash import BashOperator  # type: ignore[no-redef]
        from airflow.operators.python import ExternalPythonOperator  # type: ignore[no-redef]

        AIRFLOW = True
    except ImportError:
        AIRFLOW = False


class FallbackDAG:
    """Just enough of airflow DAG to hold tasks and their order."""

    _current: list[FallbackDAG] = []

    def __init__(self, dag_id: str, **kwargs: Any) -> None:
        self.dag_id = dag_id
        self.kwargs = kwargs
        self.default_args = kwargs.get("default_args", {})
        self.task_dict: dict[str, FallbackOperator] = {}

    def __enter__(self) -> FallbackDAG:
        FallbackDAG._current.append(self)
        return self

    def __exit__(self, *exc: object) -> None:
        FallbackDAG._current.pop()

    @property
    def task_ids(self) -> list[str]:
        return list(self.task_dict)

    def get_task(self, task_id: str) -> FallbackOperator:
        return self.task_dict[task_id]


class FallbackOperator:
    def __init__(self, task_id: str, **kwargs: Any) -> None:
        self.task_id = task_id
        self.kwargs = kwargs
        self.upstream_task_ids: set[str] = set()
        self.downstream_task_ids: set[str] = set()
        if not FallbackDAG._current:
            raise RuntimeError(f"task {task_id} created outside a DAG")
        self.dag = FallbackDAG._current[-1]
        if task_id in self.dag.task_dict:
            raise ValueError(f"duplicate task id {task_id}")
        self.dag.task_dict[task_id] = self

    def _link(self, others: FallbackOperator | Iterable[FallbackOperator]) -> list[FallbackOperator]:
        items = [others] if isinstance(others, FallbackOperator) else list(others)
        for other in items:
            self.downstream_task_ids.add(other.task_id)
            other.upstream_task_ids.add(self.task_id)
        return items

    def __rshift__(self, others: Any) -> Any:
        self._link(others)
        return others

    def __lshift__(self, others: Any) -> Any:
        items = [others] if isinstance(others, FallbackOperator) else list(others)
        for other in items:
            other._link(self)
        return others

    def __rrshift__(self, others: Iterable[FallbackOperator]) -> FallbackOperator:
        for other in others:
            other._link(self)
        return self


if not AIRFLOW:
    DAG = FallbackDAG  # type: ignore[assignment,misc]
    BashOperator = FallbackOperator  # type: ignore[assignment,misc]
    ExternalPythonOperator = FallbackOperator  # type: ignore[assignment,misc]


PYTHON = os.environ.get("CREWOPS_PYTHON", "/opt/venv/bin/python")


def python_task(task_id: str, function: Callable[..., Any], **kwargs: Any) -> Any:
    return ExternalPythonOperator(task_id=task_id, python=PYTHON, python_callable=function, expect_airflow=False,
                                  **kwargs)


def alert(context: dict[str, Any]) -> None:
    """Failure callback: one error line in the task's log. Airflow is not scraped and has no alert rule, so a failed
    task shows only there and on Airflow's own page."""
    task = context.get("task_instance")
    log.error("CrewOps task failed: %s", getattr(task, "task_id", "unknown"))


def default_args(owner: str = "crewops") -> dict[str, Any]:
    """Every task but the gates retries 3 times and alerts on failure; each is idempotent by run date ({{ ds }})."""
    return {"owner": owner, "retries": 3, "retry_delay": timedelta(minutes=5), "on_failure_callback": alert}


Task = Callable[..., Any]
