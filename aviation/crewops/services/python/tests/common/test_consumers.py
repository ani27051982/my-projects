# Author: Animesh Kumar Dubey
"""The consumer runner (restart, counts, readiness), the debouncer and the consumer lifespan."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from crewops.common import consumers as cs
from crewops.common.telemetry import Metrics


def _wait(check, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    return check()


def test_group_ids():
    assert cs.group_id("risk-engine", {}) == "risk-engine"
    assert cs.group_id("risk-engine", {"CONSUMER_GROUP": "risk-blue"}) == "risk-blue"
    a, b = cs.broadcast_group("risk-engine"), cs.broadcast_group("risk-engine")
    assert a.startswith("risk-engine-") and a != b


def test_runner_counts_restarts_and_stops():
    metrics = Metrics("test-consumers")
    calls = {"n": 0}
    handled = []

    def consume(bootstrap, group, topics, handle, stop, **options):
        calls["n"] += 1
        assert (bootstrap, group, topics, options) == ("k:9092", "g", ["t"], {"commit": False})
        if calls["n"] == 1:
            raise ConnectionError("broker away")
        if calls["n"] == 2:
            handle("t", {"ok": 1})
            with pytest.raises(KeyError):
                handle("t", {})
            return  # returning before stop counts as a failure too
        while not stop():
            time.sleep(0.005)

    def handle(topic, event):
        handled.append(event["ok"])

    runner = cs.ConsumerRunner(
        "feed", "g", ["t"], handle, consume, "k:9092", metrics, restart_s=0.01, options={"commit": False}
    )
    assert not runner.alive and not cs.runners_ready([runner])
    runner.start()
    runner.start()  # already running: no second thread
    assert _wait(lambda: calls["n"] >= 3)
    assert runner.alive and cs.runners_ready([runner])
    status = runner.status()
    assert status["handled"] == 1 and status["failed"] == 1 and status["restarts"] == 2
    assert "returned before it was stopped" in status["last_error"] and handled == [1]
    sample = metrics.registry.get_sample_value(
        "crewops_events_total", {"service": "test-consumers", "topic": "t", "outcome": "consumed"}
    )
    assert sample == 1
    runner.stop()
    assert not runner.alive


def test_runner_stops_while_waiting_to_restart():
    def consume(*args, **kwargs):
        raise RuntimeError("down")

    runner = cs.ConsumerRunner("feed", "g", ["t"], lambda t, e: None, consume, restart_s=30)
    runner.start()
    assert _wait(lambda: runner.restarts == 1)
    started = time.monotonic()
    runner.stop()
    assert time.monotonic() - started < 5 and not runner.alive


def test_runner_ending_cleanly_on_stop():
    stop_seen = threading.Event()

    def consume(bootstrap, group, topics, handle, stop):
        while not stop():
            time.sleep(0.005)
        stop_seen.set()

    runner = cs.ConsumerRunner("feed", "g", ["t"], lambda t, e: None, consume)
    runner.start()
    assert _wait(lambda: runner.alive)
    runner.stop()
    assert stop_seen.is_set() and runner.restarts == 0


def test_kafka_consumers_only_with_a_broker():
    spec = [("feed", "g", ["t"], lambda t, e: None, {})]
    assert cs.kafka_consumers("svc", spec, env={}) == []
    [runner] = cs.kafka_consumers("svc", spec, env={"KAFKA_BOOTSTRAP": "k:9092"}, consume=lambda *a, **k: None)
    assert runner.bootstrap == "k:9092" and runner.group == "g"


def test_debouncer_quiet_window_max_wait_and_failures():
    now = {"t": 0.0}
    runs = []

    def action(key, value):
        if value == "boom":
            raise RuntimeError("bad run")
        runs.append((key, value))
        return value

    d = cs.Debouncer("work", action, quiet_s=5, max_wait_s=12, clock=lambda: now["t"], metrics=Metrics("deb"))
    d.offer("a", 1)
    now["t"] = 4
    d.offer("a", 2)
    assert d.flush() == [] and d.pending == 1
    now["t"] = 9.5
    assert d.flush() == [2] and runs == [("a", 2)]
    for t in (10, 14, 18, 22):  # a steady stream: max_wait still runs it
        now["t"] = t
        d.offer("b", t)
        d.flush()
    assert runs[-1] == ("b", 22)
    d.offer("c", "boom")
    assert d.flush(force=True) == [] and d.failures == 1 and "bad run" in d.status()["last_error"]
    assert d.status()["runs"] == 2 and d.status()["offers"] == 7


def test_debouncer_thread_and_lifespan():
    done = threading.Event()
    d = cs.Debouncer("work", lambda k, v: done.set(), quiet_s=0.01, max_wait_s=1, tick_s=0.01)
    runner = cs.ConsumerRunner(
        "feed", "g", ["t"], lambda t, e: None, lambda *a, stop, **k: [time.sleep(0.005) for _ in iter(stop, True)]
    )
    started, stopped = [], []
    app = FastAPI(
        lifespan=cs.consumer_lifespan(
            [runner], on_start=lambda: (started.append(1), d.start()), on_stop=lambda: (stopped.append(1), d.stop())
        )
    )
    with TestClient(app):
        d.start()  # already running: no second thread
        d.offer("k", 1)
        assert done.wait(5) and _wait(lambda: runner.alive)
    assert started == [1] and stopped == [1] and not runner.alive
    plain = FastAPI(lifespan=cs.consumer_lifespan([]))
    with TestClient(plain):
        pass


def test_runner_without_metrics_still_counts_what_it_handles():
    def handle(topic, event):
        if event.get("bad"):
            raise ValueError("bad event")

    runner = cs.ConsumerRunner("plain", "g", ["t"], handle, consume=lambda *a, **k: None)
    runner.handle("t", {"ok": 1})
    with pytest.raises(ValueError):
        runner.handle("t", {"bad": True})
    assert (runner.handled, runner.failed) == (1, 1) and runner.last_at is not None


def test_runner_stopped_before_it_runs_never_consumes_and_stop_without_a_thread_is_safe():
    calls = []
    runner = cs.ConsumerRunner("idle", "g", ["t"], lambda t, e: None, consume=lambda *a, **k: calls.append(a))
    runner.stop()  # no thread yet: nothing to join
    runner._run()  # the stop flag is already set, so the loop never starts
    assert calls == [] and runner.restarts == 0 and runner.alive is False


def test_debouncer_without_metrics_counts_failures_and_stops_without_a_thread():
    def action(key, value):
        raise RuntimeError(f"cannot run {key}")

    deb = cs.Debouncer("plain", action, quiet_s=0.0, clock=lambda: 0.0)
    deb.offer("ATL", 1)
    assert deb.flush(force=True) == []
    assert deb.failures == 1 and deb.runs == 0 and deb.last_error == "RuntimeError: cannot run ATL"
    assert deb.pending == 0  # the key is dropped; the next event offers it again
    deb.stop()  # never started: nothing to join
