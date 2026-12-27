# Author: Animesh Kumar Dubey
"""Drift figures: quiet when nothing changed, loud when something did, silent without data."""

import threading
from datetime import UTC, datetime

import numpy as np
import psycopg
import pytest

import app.drift_monitor as drift
from app.drift_monitor import DriftMonitor, category_psi, event_figures, model_figures, number_psi
from app.forecast import FORECAST_FEATURE_NAMES, generate_synthetic_forecast_data
from app.risk import RISK_FEATURE_NAMES, generate_synthetic_risk_data


def event(recent, source="carrier", unusual=False):
    return (recent, source, "carrier_outage", "routine", "2", "1", unusual)


def test_psi_is_small_for_the_same_and_large_for_another_world():
    same = ["a"] * 500 + ["b"] * 500
    assert category_psi(same, same) == pytest.approx(0)
    assert category_psi(same, ["a"] * 950 + ["b"] * 50) > 0.25
    assert category_psi(same, ["new"] * 1_000) > 0.25
    random = np.random.default_rng(1)
    normal = random.normal(size=2_000)
    assert number_psi(normal, random.normal(size=2_000)) < 0.1
    assert number_psi(normal, normal + 2) > 0.25
    assert number_psi(np.zeros(200), np.ones(200)) >= 0  # One value only is still a figure.


def test_a_changed_event_stream_shows_in_the_right_feature():
    rows = [event(False, "carrier")] * 200 + [event(False, "supplier")] * 200
    rows += [event(True, "warehouse", unusual=n % 2 == 0) for n in range(200)]
    figures = event_figures(rows)
    by_feature = {labels["feature"]: value for value, labels in figures["commerce_event_drift"]}
    assert by_feature["source"] > 0.25
    assert by_feature["event_type"] < 0.1
    rates = {labels["period"]: value for value, labels in figures["commerce_event_anomaly_rate"]}
    assert rates == {"last_day": 0.5, "two_weeks_before": 0.0}


def test_too_few_events_say_nothing():
    figures = event_figures([event(True)] * 5 + [event(False)] * 500)
    assert figures == {"commerce_event_drift": [], "commerce_event_anomaly_rate": []}
    unjudged = [event(recent, unusual=None) for recent in (True, False) for _ in range(150)]
    figures = event_figures(unjudged)
    assert len(figures["commerce_event_drift"]) == 5
    assert figures["commerce_event_anomaly_rate"] == []


def run_of(tool, names, vector, p50=(10.0, 20.0)):
    result = {
        "hours_until_stockout": {"p50": p50[0]},
        "delivery_delay_hours": {"p50": p50[1]},
    }
    features = dict(zip(names, map(float, vector), strict=True))
    return {"tool": tool, "features": features, "result": result}


def test_model_inputs_are_compared_with_the_training_data():
    usual = generate_synthetic_risk_data(400, seed=5)[0]
    rows = [([run_of("risk_score", RISK_FEATURE_NAMES, row)], None, None, None) for row in usual]
    figures = model_figures(rows)["commerce_model_input_drift"]
    assert len(figures) == 5 and all(value < 0.1 for value, _ in figures)

    strange = generate_synthetic_forecast_data(200, seed=5)[0]
    strange[:, 0] = 9_999_999
    rows = [
        ([run_of("forecast", FORECAST_FEATURE_NAMES, row)], None, None, None) for row in strange
    ]
    figures = model_figures(rows)["commerce_model_input_drift"]
    by_feature = {labels["feature"]: value for value, labels in figures}
    assert by_feature["on_hand_units"] > 0.25
    assert by_feature["inbound_eta_hours"] < 0.1


def test_a_figure_nobody_gave_is_not_compared():
    usual = generate_synthetic_forecast_data(200, seed=5)[0]
    form = ("on_hand_units", "daily_demand_units", "supplier_delay_hours")
    rows = []
    for number, row in enumerate(usual):
        run = run_of("forecast", FORECAST_FEATURE_NAMES, row)
        run["features"] = {
            name: value
            for name, value in run["features"].items()
            if name in form or (name == "inbound_units" and number < drift.MIN_ROWS - 1)
        }
        rows.append(([run], None, None, None))
    figures = model_figures(rows)["commerce_model_input_drift"]
    by_feature = {labels["feature"]: value for value, labels in figures}
    assert set(by_feature) == set(form)  # Too few runs gave inbound_units.
    assert max(by_feature.values()) < 0.1


def test_forecast_error_needs_closed_cases():
    now = datetime.now(UTC)
    run = run_of("forecast", FORECAST_FEATURE_NAMES, [1] * 8, p50=(100.0, 20.0))
    rows = [([run], 90.0, 26.0, now)] * 10 + [([run], None, None, None)] * 50 + [(None,) * 4]
    errors = {
        labels["target"]: value
        for value, labels in model_figures(rows)["commerce_forecast_error_hours"]
    }
    assert errors == {"hours_until_stockout": 10.0, "delivery_delay_hours": 6.0}
    no_stockout = [([run], None, 26.0, now)] * 10
    (only,) = model_figures(no_stockout)["commerce_forecast_error_hours"]
    assert only == (6.0, {"target": "delivery_delay_hours"})


class Database:
    def __init__(self, events):
        self.events = events

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def execute(self, query):
        self.rows = self.events if query is drift.EVENTS else []
        return self

    def fetchall(self):
        return self.rows


def test_the_last_figures_stay_while_the_database_is_away(caplog):
    answers = [Database([event(True)] * 120 + [event(False)] * 120)]

    def connect():
        if not answers:
            raise psycopg.OperationalError("away")
        return answers.pop()

    monitor = DriftMonitor(connect)
    assert monitor.check() is True
    before = monitor.figures
    assert len(before["commerce_event_drift"]) == 5
    assert monitor.check() is False
    assert monitor.figures is before
    assert "Drift not checked: OperationalError" in caplog.text
    observations = monitor._reader("commerce_event_drift")(None)
    assert {o.attributes["feature"] for o in observations} == set(drift.EVENT_FEATURES)
    assert monitor._reader("commerce_forecast_error_hours")(None) == []


def test_it_checks_until_it_is_told_to_stop(monkeypatch):
    stopping = threading.Event()
    connections = []

    def connect(url, connect_timeout):
        connections.append(url)
        if len(connections) == 3:
            stopping.set()
        return Database([])

    monkeypatch.setenv("DATABASE_URL", "postgresql://unit/db")
    monkeypatch.setenv("DRIFT_CHECK_SECONDS", "0.01")
    monkeypatch.setattr(drift.psycopg, "connect", connect)
    monkeypatch.setattr(drift.signal, "signal", lambda name, stop: None)
    drift.main(stopping)
    assert connections == ["postgresql://unit/db"] * 3
