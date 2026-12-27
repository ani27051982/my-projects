"""Kafka consumers inside a FastAPI service: a supervised consumer thread per topic set, a debouncer that turns a
burst of events into one piece of work, and the app lifespan that starts and stops them.

Every service that reads the bus builds its consumers with `kafka_consumers` (nothing when KAFKA_BOOTSTRAP is
unset, so tests and local runs without a broker stay HTTP-only), starts them in `consumer_lifespan`, and folds
`runners_ready` into its readiness probe, so a pod whose consumer has died is taken out of service.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from functools import partial
from typing import Any

from crewops.common.bus import DeliveryError, KafkaBus, consume_forever
from crewops.common.telemetry import Metrics

log = logging.getLogger(__name__)

Handle = Callable[[str, dict[str, Any]], None]
# consume(bootstrap, group, topics, handle, stop) -> returns when stop() is true; raises when the consumer fails.
ConsumeFn = Callable[..., None]


def group_id(default: str, env: dict[str, str] | None = None) -> str:
    """The consumer group: CONSUMER_GROUP when set (the Helm chart sets it to the KEDA ScaledObject's group), else
    the service name."""
    env = dict(os.environ) if env is None else env
    return env.get("CONSUMER_GROUP", "") or default


def broadcast_group(service: str) -> str:
    """A group of its own for one replica: every replica sees every message (state feeds, not work queues)."""
    return f"{service}-{os.environ.get('HOSTNAME', '') or uuid.uuid4().hex[:8]}-{uuid.uuid4().hex[:6]}"


class ConsumerRunner:
    """Runs one consumer on a daemon thread and restarts it with back-off when it fails. Counts what it handles,
    so /state and the readiness probe can tell a live consumer from a dead one."""

    def __init__(
        self,
        name: str,
        group: str,
        topics: Iterable[str],
        handle: Handle,
        consume: ConsumeFn,
        bootstrap: str = "",
        metrics: Metrics | None = None,
        restart_s: float = 5.0,
        options: dict[str, Any] | None = None,
    ) -> None:
        self.name, self.group, self.topics = name, group, list(topics)
        self.handle_fn, self.consume = handle, consume
        self.bootstrap = bootstrap
        self.metrics = metrics
        self.restart_s = restart_s
        self.options = dict(options or {})
        self.handled = self.failed = self.restarts = 0
        self.last_error: str | None = None
        self.last_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False

    # The handler the consumer calls: counts, and lets errors through so consume_forever dead-letters them.
    def handle(self, topic: str, event: dict[str, Any]) -> None:
        try:
            self.handle_fn(topic, event)
        except Exception:
            self.failed += 1
            if self.metrics is not None:
                self.metrics.count(topic, "consume_failed")
            raise
        self.handled += 1
        self.last_at = time.time()
        if self.metrics is not None:
            self.metrics.count(topic, "consumed")

    @property
    def alive(self) -> bool:
        return self._running and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"consumer-{self.name}", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self._running = True
        log.info("consumer %s started: group %s, topics %s", self.name, self.group, self.topics)
        try:
            while not self._stop.is_set():
                try:
                    self.consume(
                        self.bootstrap, self.group, self.topics, self.handle, stop=self._stop.is_set, **self.options
                    )
                    if self._stop.is_set():
                        break
                    raise RuntimeError("consumer returned before it was stopped")
                except Exception as exc:  # noqa: BLE001 - restart after a pause; the probe shows the error
                    self.restarts += 1
                    self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                    log.warning("consumer %s failed, restarting in %gs: %s", self.name, self.restart_s, exc)
                    if self._stop.wait(self.restart_s):
                        break
        finally:
            self._running = False

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "group": self.group,
            "topics": self.topics,
            "alive": self.alive,
            "handled": self.handled,
            "failed": self.failed,
            "restarts": self.restarts,
            "last_error": self.last_error,
            "last_at": self.last_at,
        }


def runners_ready(runners: Iterable[ConsumerRunner]) -> bool:
    return all(r.alive for r in runners)


def kafka_consumers(
    service: str,
    specs: list[tuple[str, str, list[str], Handle, dict[str, Any]]],
    metrics: Metrics | None = None,
    env: dict[str, str] | None = None,
    consume: ConsumeFn | None = None,
) -> list[ConsumerRunner]:
    """One runner per (name, group, topics, handle, options) when KAFKA_BOOTSTRAP is set; [] otherwise.
    Failed messages go to <topic>.dlq through a producer on the same broker."""
    env = dict(os.environ) if env is None else env
    bootstrap = env.get("KAFKA_BOOTSTRAP", "")
    if not bootstrap:
        return []
    if consume is None:
        consume = partial(consume_forever, dlq=KafkaBus(bootstrap), metrics=metrics)
    return [
        ConsumerRunner(name, group, topics, handle, consume, bootstrap, metrics, options=options)
        for name, group, topics, handle, options in specs
    ]


def consumer_lifespan(
    runners: list[ConsumerRunner], on_start: Callable[[], None] | None = None, on_stop: Callable[[], None] | None = None
) -> Any:
    """An app lifespan that starts the runners (and `on_start`) and stops them on shutdown."""

    @contextlib.asynccontextmanager
    async def lifespan(app: Any) -> AsyncIterator[None]:
        if on_start is not None:
            on_start()
        for runner in runners:
            runner.start()
        yield
        for runner in runners:
            runner.stop()
        if on_stop is not None:
            on_stop()

    return lifespan


class Debouncer:
    """Collects work keys and runs `action(key, value)` once a key has been quiet for `quiet_s`, or at the latest
    `max_wait_s` after its first offer, so a burst of events gives one run and a steady stream still runs.
    `offer` keeps the newest value per key. `flush` runs what is due now (all of it with force=True); the
    background thread calls it every `tick_s`. A failing action is logged and counted; the key is dropped, so
    the next event offers it again. Only when the broker did not take the result is the key kept for another try.
    `stop` runs what is still waiting, because the messages behind it are committed."""

    def __init__(
        self,
        name: str,
        action: Callable[[str, Any], Any],
        quiet_s: float = 5.0,
        max_wait_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        metrics: Metrics | None = None,
        tick_s: float = 0.5,
    ) -> None:
        self.name, self.action = name, action
        self.quiet_s, self.max_wait_s = quiet_s, max_wait_s
        self.clock = clock
        self.metrics = metrics
        self.tick_s = tick_s
        self._pending: dict[str, tuple[Any, float, float]] = {}  # key -> (value, first offer, last offer)
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.runs = self.failures = self.offers = 0
        self.last_error: str | None = None

    def offer(self, key: str, value: Any) -> None:
        now = self.clock()
        with self._lock:
            first = self._pending[key][1] if key in self._pending else now
            self._pending[key] = (value, first, now)
            self.offers += 1

    def _keep(self, key: str, value: Any) -> None:
        """Wait another quiet period with this value, unless a newer one has come in."""
        now = self.clock()
        with self._lock:
            self._pending.setdefault(key, (value, now, now))

    @property
    def pending(self) -> int:
        with self._lock:
            return len(self._pending)

    def _due(self, force: bool) -> list[tuple[str, Any]]:
        now = self.clock()
        with self._lock:
            keys = [
                k
                for k, (_, first, last) in self._pending.items()
                if force or now - last >= self.quiet_s or now - first >= self.max_wait_s
            ]
            return [(k, self._pending.pop(k)[0]) for k in keys]

    def flush(self, force: bool = False) -> list[Any]:
        out = []
        with self._run_lock:  # one run at a time
            for key, value in self._due(force):
                try:
                    out.append(self.action(key, value))
                    self.runs += 1
                    if self.metrics is not None:
                        self.metrics.count(self.name, "debounced_run")
                except Exception as exc:  # noqa: BLE001 - logged and counted; the next offer tries again
                    self.failures += 1
                    self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                    if self.metrics is not None:
                        self.metrics.count(self.name, "debounced_failed")
                    log.exception("%s run for %s failed", self.name, key)
                    if isinstance(exc, DeliveryError):
                        self._keep(key, value)
        return out

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name=f"debounce-{self.name}", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_s):
            self.flush()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        self.flush(force=True)

    def status(self) -> dict[str, Any]:
        return {
            "pending": self.pending,
            "offers": self.offers,
            "runs": self.runs,
            "failures": self.failures,
            "last_error": self.last_error,
            "quiet_s": self.quiet_s,
            "max_wait_s": self.max_wait_s,
        }
