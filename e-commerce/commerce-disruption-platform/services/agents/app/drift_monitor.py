# Author: Animesh Kumar Dubey
"""Watch whether the world still looks like the one the models were built for.

Every few minutes this small service reads the API's database and publishes four figures:

* ``commerce_event_drift``: population stability index (PSI) per event feature, the last day
  against the 14 days before it. Below 0.1 is normal, above 0.25 is a real shift.
* ``commerce_event_anomaly_rate``: the share of unusual events, for both periods.
* ``commerce_model_input_drift``: PSI of what the risk model and the forecaster were given in the
  last 30 days, against the data they were trained on.
* ``commerce_forecast_error_hours``: how far the middle forecast was from the real outcome of the
  last closed cases, on average.

A figure appears only when there is enough data behind it, and a model input is compared only over
the runs that gave it. Alerts on them are in the Prometheus rules.
Run with:  python -m app.drift_monitor
"""

from __future__ import annotations

import logging
import os
import signal
import threading
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import numpy as np
import psycopg
from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation

from app import telemetry
from app.forecast import FORECAST_FEATURE_NAMES, TARGETS, generate_synthetic_forecast_data
from app.risk import RISK_FEATURE_NAMES, generate_synthetic_risk_data

log = logging.getLogger("commerce.agents.drift")
MIN_ROWS = 100
MIN_CLOSED_CASES = 10
EVENT_FEATURES = ("source", "event_type", "urgency", "hour_of_day", "summary_length")
EVENTS = """
    SELECT received_at >= now() - interval '1 day', source, event_type,
           coalesce(triage_urgency, 'none'), (extract(hour FROM occurred_at) / 6)::int::text,
           width_bucket(length(summary), 0, 400, 5)::text, anomalous
    FROM commerce.case_event WHERE received_at >= now() - interval '15 days'
"""
RUNS = """
    SELECT result::jsonb -> 'tool_runs', stockout_hours, delay_hours, recorded_at
    FROM (SELECT i.result, o.stockout_hours, o.delay_hours, o.recorded_at, i.finished_at
          FROM commerce.investigation i
          LEFT JOIN commerce.approval_decision a ON a.investigation_id = i.id
          LEFT JOIN commerce.case_outcome o ON o.case_id = a.case_id
          WHERE i.status = 'DONE' AND i.finished_at >= now() - interval '30 days') runs
    ORDER BY finished_at DESC LIMIT 5000
"""


def psi(expected: Sequence[float], actual: Sequence[float]) -> float:
    """Population stability index of two lists of counts over the same bins."""
    e = np.asarray(expected, dtype=float) + 0.5
    a = np.asarray(actual, dtype=float) + 0.5
    e, a = e / e.sum(), a / a.sum()
    return float(np.sum((a - e) * np.log(a / e)))


def category_psi(before: Sequence[str], now: Sequence[str]) -> float:
    labels = sorted(set(before) | set(now))
    return psi([before.count(x) for x in labels], [now.count(x) for x in labels])


def number_psi(before: np.ndarray, now: np.ndarray, bins: int = 5) -> float:
    """PSI over bins that hold equal shares of the earlier values."""
    edges = np.unique(np.quantile(before, np.linspace(0, 1, bins + 1)[1:-1]))
    count = len(edges) + 1
    return psi(
        np.bincount(np.searchsorted(edges, before, side="right"), minlength=count),
        np.bincount(np.searchsorted(edges, now, side="right"), minlength=count),
    )


Figures = dict[str, list[tuple[float, dict[str, str]]]]


def event_figures(rows: Iterable[Sequence[Any]]) -> Figures:
    periods: dict[bool, list[Sequence[Any]]] = {True: [], False: []}
    for row in rows:
        periods[bool(row[0])].append(row[1:])
    now, before = periods[True], periods[False]
    figures: Figures = {"commerce_event_drift": [], "commerce_event_anomaly_rate": []}
    if min(len(now), len(before)) < MIN_ROWS:
        return figures
    for column, name in enumerate(EVENT_FEATURES):
        value = category_psi([row[column] for row in before], [row[column] for row in now])
        figures["commerce_event_drift"].append((value, {"feature": name}))
    for period, part in (("last_day", now), ("two_weeks_before", before)):
        judged = [row[-1] for row in part if row[-1] is not None]
        if len(judged) >= MIN_ROWS:
            rate = sum(judged) / len(judged)
            figures["commerce_event_anomaly_rate"].append((rate, {"period": period}))
    return figures


def model_figures(rows: Iterable[Sequence[Any]]) -> Figures:
    errors: dict[str, list[float]] = {target: [] for target in TARGETS}
    names = {"risk_score": RISK_FEATURE_NAMES, "forecast": FORECAST_FEATURE_NAMES}
    given: dict[str, dict[str, list[float]]] = {
        tool: {name: [] for name in features} for tool, features in names.items()
    }
    for runs, stockout, delay, recorded_at in rows:
        last: dict[str, dict[str, Any]] = {run["tool"]: run for run in runs or []}
        for tool, run in last.items():
            for name in given[tool].keys() & run["features"].keys():
                given[tool][name].append(float(run["features"][name]))
        if recorded_at is not None and "forecast" in last:
            for target, actual in zip(TARGETS, (stockout, delay), strict=True):
                if actual is not None:
                    errors[target].append(abs(last["forecast"]["result"][target]["p50"] - actual))
    figures: Figures = {"commerce_model_input_drift": [], "commerce_forecast_error_hours": []}
    trained_on = {
        "risk_score": generate_synthetic_risk_data()[0],
        "forecast": generate_synthetic_forecast_data()[0],
    }
    for tool, features in given.items():
        for column, (name, values) in enumerate(features.items()):
            if len(values) < MIN_ROWS:
                continue
            value = number_psi(trained_on[tool][:, column], np.asarray(values))
            figures["commerce_model_input_drift"].append((value, {"model": tool, "feature": name}))
    for target, found in errors.items():
        if len(found) >= MIN_CLOSED_CASES:
            figures["commerce_forecast_error_hours"].append(
                (float(np.mean(found)), {"target": target})
            )
    return figures


class DriftMonitor:
    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect
        self.figures: Figures = {}
        self.checked = 0
        meter = metrics.get_meter(telemetry.INSTRUMENTATION_NAME)
        for name, about in (
            ("commerce_event_drift", "PSI of event features, last day against two weeks before."),
            ("commerce_event_anomaly_rate", "Share of unusual events."),
            ("commerce_model_input_drift", "PSI of model inputs against the training data."),
            ("commerce_forecast_error_hours", "Mean distance of the P50 forecast from outcomes."),
        ):
            meter.create_observable_gauge(name, callbacks=[self._reader(name)], description=about)

    def _reader(self, name: str) -> Callable[[CallbackOptions], list[Observation]]:
        return lambda _: [
            Observation(value, labels) for value, labels in self.figures.get(name, [])
        ]

    def check(self) -> bool:
        """Read once. When the database is away, the last figures stay."""
        try:
            with self._connect() as connection:
                events = connection.execute(EVENTS).fetchall()
                runs = connection.execute(RUNS).fetchall()
        except psycopg.Error as error:
            log.warning("Drift not checked: %s", type(error).__name__)
            return False
        self.figures = event_figures(events) | model_figures(runs)
        self.checked += 1
        return True

    def run(self, every_seconds: float, stopping: threading.Event) -> None:
        while not stopping.is_set():
            self.check()
            stopping.wait(every_seconds)


def main(stopping: threading.Event | None = None) -> None:
    stopping = stopping or threading.Event()
    telemetry.configure_telemetry("commerce-drift-monitor")
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    database_url = os.environ["DATABASE_URL"]
    monitor = DriftMonitor(lambda: psycopg.connect(database_url, connect_timeout=5))
    monitor.run(float(os.getenv("DRIFT_CHECK_SECONDS", "300")), stopping)
    telemetry.shut_down()


if __name__ == "__main__":
    main()
