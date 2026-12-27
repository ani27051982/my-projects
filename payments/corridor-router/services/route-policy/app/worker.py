# Author: Animesh Kumar Dubey
"""Outcome worker: Kafka attempt outcomes in, shared route health out.

The Java payout API publishes one JSON event per partner attempt to the
corridor.attempt-outcomes topic. This worker keeps the health monitor for all
routes and pushes every update to the Feast feature server, so all route
policy replicas route with the same view of partner health.

What it does when something goes wrong:

- An event that cannot be read goes to corridor.attempt-outcomes.dlq at once,
  because trying again would not help.
- The same event twice counts once.
- After a Kafka outage events do not arrive in order. A result more than a minute older than the
  newest one of its route no longer counts, so late failures cannot take a recovered partner down.
- While the feature server is down, the worker keeps counting and pushes the
  newest health when the server is back. It confirms events to Kafka only when
  everything has been pushed, so a restart in between reads them again.
- After a restart it continues from the health that is stored in Feast.

Run with:  python -m app.worker
"""

from __future__ import annotations

import json
import logging
import os
import signal
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime

from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server

from app import kafka
from app.health import HealthMonitor, RouteHealth
from app.online_features import FeatureServerClient
from app.resilience import Unavailable
from app.telemetry import setup_logging

log = logging.getLogger("route-policy.worker")

TOPIC = "corridor.attempt-outcomes"
DEAD_LETTERS = TOPIC + ".dlq"
REMEMBERED_EVENTS = 50_000
LATE_SECONDS = 60.0  # events of the same minute arrive in any order all the time


class WorkerMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.events = Counter(
            "corridor_worker_events", "Events by result", ["result"], registry=self.registry
        )
        self.waiting = Gauge(
            "corridor_worker_unpushed_routes",
            "Routes whose newest health has not reached the feature server",
            registry=self.registry,
        )


class OutcomeWorker:
    def __init__(
        self,
        consumer: kafka.Consumer,
        features: FeatureServerClient,
        dead_letters: kafka.Producer,
        retry_every: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.consumer = consumer
        self.features = features
        self.dead_letters = dead_letters
        self.retry_every = retry_every
        self.clock = clock
        self.metrics = WorkerMetrics()
        self.health = HealthMonitor()
        self.running = True
        self.known_routes: set[str] = set()
        self.unpushed: dict[str, RouteHealth] = {}
        self.uncommitted = False
        self.retry_at = 0.0
        self.seen: OrderedDict[str, None] = OrderedDict()

    def handle(self, msg: kafka.Message) -> str:
        """Apply one event and say what became of it."""
        raw = msg.value() or b""
        try:
            event = json.loads(raw)
            event_id = str(event["eventId"])
            route_id = str(event["routeId"])
            success = event["success"]
            latency = float(event.get("latencyMs", 0.0))
            occurred = datetime.fromisoformat(event["occurredAt"]).timestamp()
            if not isinstance(success, bool):
                raise ValueError("success is not true or false")
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("Event sent to the dead letters: %s: %s", type(exc).__name__, exc)
            kafka.send_and_wait(self.dead_letters, DEAD_LETTERS, raw, msg.key(), error=repr(exc))
            return "rejected"
        if event_id in self.seen:
            return "repeated"
        if event.get("status") == "HARD_FAILED":
            # A closed account or a wrong name says nothing about how well the partner works.
            return "not about the partner"
        self._continue_from_feast(route_id)
        if occurred < self.health.get(route_id).updated_at - LATE_SECONDS:
            return "out of date"
        self.unpushed[route_id] = self.health.record(route_id, success, latency, occurred)
        self.seen[event_id] = None
        if len(self.seen) > REMEMBERED_EVENTS:
            self.seen.popitem(last=False)
        return "applied"

    def _continue_from_feast(self, route_id: str) -> None:
        if route_id in self.known_routes:
            return
        while self.running:
            try:
                self.health.restore(self.features.route_health([route_id]))
                self.known_routes.add(route_id)
                return
            except Unavailable as exc:
                # Starting from zero here would overwrite good history with a guess.
                log.warning("Waiting for the feature server: %s", exc)
                self.metrics.waiting.set(len(self.unpushed) + 1)
                time.sleep(self.retry_every)

    def assigned(self, _consumer, partitions) -> None:
        """Start from Feast again: another worker may have counted these routes meanwhile, and
        Kafka delivers every event that was not confirmed once more."""
        log.info("Now reading %d partitions", len(partitions))
        self.health = HealthMonitor()
        self.known_routes.clear()
        self.unpushed.clear()
        self.seen.clear()
        self.uncommitted = False

    def push(self) -> None:
        """Send what is waiting, and confirm to Kafka once nothing is."""
        if self.unpushed and self.clock() >= self.retry_at:
            try:
                for route_id, health in list(self.unpushed.items()):
                    self.features.push(health)
                    del self.unpushed[route_id]
            except Unavailable as exc:
                log.warning("Route health will be pushed later: %s", exc)
                self.retry_at = self.clock() + self.retry_every
        self.metrics.waiting.set(len(self.unpushed))
        if self.uncommitted and not self.unpushed:
            self.consumer.commit(asynchronous=False)
            self.uncommitted = False

    def run(self, until: Callable[[], bool] = lambda: False) -> None:
        self.consumer.subscribe([TOPIC], on_assign=self.assigned)
        try:
            while self.running and not until():
                msg = self.consumer.poll(0.5)
                if msg is not None and msg.error():
                    log.warning("Kafka error: %s", msg.error())
                elif msg is not None:
                    self.metrics.events.labels(self.handle(msg)).inc()
                    self.uncommitted = True
                self.push()
        finally:
            self.consumer.close()

    def stop(self, *_args) -> None:
        self.running = False


def main() -> None:
    logs = setup_logging("corridor-outcome-worker")
    worker = OutcomeWorker(
        kafka.consumer(os.getenv("KAFKA_GROUP_ID", "corridor-outcome-worker")),
        # Nobody waits for this worker, so it may be more patient than a routing request.
        FeatureServerClient(
            os.getenv("FEATURE_SERVER_URL", "http://feature-server:6566"), timeout=3.0
        ),
        kafka.producer(),
    )
    start_http_server(int(os.getenv("METRICS_PORT", "9100")), registry=worker.metrics.registry)
    signal.signal(signal.SIGTERM, worker.stop)
    worker.run()
    if logs is not None:
        logs.shutdown()


if __name__ == "__main__":
    main()
