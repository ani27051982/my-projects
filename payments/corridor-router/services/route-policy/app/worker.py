# Author: Animesh Kumar Dubey
"""Outcome worker: Kafka attempt outcomes in, shared route health out.

The Java payout API publishes one JSON event per partner attempt to the
corridor.attempt-outcomes topic. This worker keeps the health monitor for all
routes and pushes every update to the Feast feature server, so all route
policy replicas route with the same view of partner health.

Run with:  python -m app.worker
"""

from __future__ import annotations

import json
import logging
import os
import signal
from typing import Protocol

from app.health import HealthMonitor, RouteHealth
from app.online_features import FeatureServerClient

log = logging.getLogger("route-policy.worker")

TOPIC = "corridor.attempt-outcomes"


class Message(Protocol):
    def error(self): ...
    def value(self) -> bytes | None: ...


class Consumer(Protocol):
    def subscribe(self, topics: list[str]) -> None: ...
    def poll(self, timeout: float) -> Message | None: ...
    def commit(self, message: Message, asynchronous: bool = False) -> None: ...
    def close(self) -> None: ...


class OutcomeWorker:
    def __init__(self, consumer: Consumer, features: FeatureServerClient) -> None:
        self.consumer = consumer
        self.features = features
        self.health = HealthMonitor()
        self.running = True
        self.handled = 0
        self.rejected = 0

    def handle(self, raw: bytes) -> RouteHealth | None:
        """Apply one event. Malformed events are counted and skipped."""
        try:
            event = json.loads(raw)
            route_id = str(event["routeId"])
            success = bool(event["success"])
            latency = float(event.get("latencyMs", 0.0))
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("Skipping malformed outcome event: %s", exc)
            self.rejected += 1
            return None
        health = self.health.record(route_id, success, latency)
        self.features.push(health)
        self.handled += 1
        return health

    def run(self, max_messages: int | None = None) -> None:
        self.consumer.subscribe([TOPIC])
        seen = 0
        try:
            while self.running and (max_messages is None or seen < max_messages):
                msg = self.consumer.poll(1.0)
                if msg is None:
                    continue
                if msg.error():
                    log.warning("Kafka error: %s", msg.error())
                    continue
                seen += 1
                if msg.value():
                    self.handle(msg.value())
                self.consumer.commit(msg, asynchronous=False)
        finally:
            self.consumer.close()

    def stop(self, *_args) -> None:
        self.running = False


def consumer_config(bootstrap: str, group: str, env: dict[str, str] | None = None) -> dict:
    """Kafka client settings; TLS and SASL come from the same variables the Java service uses."""
    env = dict(os.environ) if env is None else env
    config: dict = {
        "bootstrap.servers": bootstrap,
        "group.id": group,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
        "security.protocol": env.get("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
    }
    if config["security.protocol"].startswith("SASL"):
        config["sasl.mechanism"] = env.get("KAFKA_SASL_MECHANISM", "PLAIN")
        config["sasl.username"] = env.get("KAFKA_SASL_USERNAME", "")
        config["sasl.password"] = env.get("KAFKA_SASL_PASSWORD", "")
    return config


def kafka_consumer(bootstrap: str, group: str) -> Consumer:  # pragma: no cover - needs a broker
    from confluent_kafka import Consumer as KafkaConsumer

    return KafkaConsumer(consumer_config(bootstrap, group))


def main() -> None:  # pragma: no cover - wiring only; OutcomeWorker is tested
    logging.basicConfig(level=logging.INFO)
    worker = OutcomeWorker(
        kafka_consumer(
            os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"),
            os.getenv("KAFKA_GROUP_ID", "corridor-outcome-worker"),
        ),
        FeatureServerClient(os.getenv("FEATURE_SERVER_URL", "http://feature-server:6566")),
    )
    signal.signal(signal.SIGTERM, worker.stop)
    worker.run()


if __name__ == "__main__":  # pragma: no cover
    main()
