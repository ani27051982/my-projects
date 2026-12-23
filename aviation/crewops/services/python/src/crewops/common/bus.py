"""A small event bus: Kafka in production, an in-memory bus in tests and local runs."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from crewops.common import contracts

Handler = Callable[[dict[str, Any]], None]


def envelope(payload: dict[str, Any]) -> dict[str, Any]:
    """Add event_id and occurred_at when missing."""
    out = {"event_id": str(uuid.uuid4()), "occurred_at": datetime.now(UTC).isoformat()}
    out.update(payload)
    return out


class Bus(Protocol):
    def publish(self, topic: str, key: str, payload: dict[str, Any]) -> dict[str, Any]: ...


class MemoryBus:
    """Delivers synchronously to subscribers and keeps every message for inspection."""

    def __init__(self, validate: bool = True) -> None:
        self.messages: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.handlers: dict[str, list[Handler]] = defaultdict(list)
        self.validate = validate

    def subscribe(self, topic: str, handler: Handler) -> None:
        self.handlers[topic].append(handler)

    def publish(self, topic: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        event = envelope(payload)
        if self.validate:
            contracts.validate(topic, event)
        self.messages[topic].append(event)
        for handler in list(self.handlers[topic]):
            handler(event)
        return event


class KafkaBus:  # pragma: no cover - exercised against a real broker in the integration tests
    """confluent-kafka producer with idempotence on; every payload is checked against its contract."""

    def __init__(self, bootstrap: str) -> None:
        from confluent_kafka import Producer

        self.producer = Producer({"bootstrap.servers": bootstrap, "enable.idempotence": True, "acks": "all"})

    def publish(self, topic: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        event = envelope(payload)
        contracts.validate(topic, event)
        self.producer.produce(topic, key=key.encode(), value=json.dumps(event).encode())
        self.producer.poll(0)
        return event

    def flush(self) -> None:
        self.producer.flush(10)


def bus_from_env() -> Bus:
    """KafkaBus when KAFKA_BOOTSTRAP is set (as in Compose and Kubernetes), else an in-memory bus."""
    import os

    bootstrap = os.environ.get("KAFKA_BOOTSTRAP", "")
    if bootstrap:  # pragma: no cover - needs a broker
        return KafkaBus(bootstrap)
    return MemoryBus()


def consume_forever(
    bootstrap: str,
    group: str,
    topics: list[str],
    handle: Callable[[str, dict[str, Any]], None],
    dlq: KafkaBus | None = None,
    stop: Callable[[], bool] = lambda: False,
    retry_on: tuple[type[BaseException], ...] = (),
    pause_s: float = 2.0,
    commit: bool = True,
    offset_reset: str = "earliest",
) -> None:  # pragma: no cover
    """Consume with manual commits (after the handler returns); a message that fails goes to <topic>.dlq with the
    error. A failure listed in `retry_on` (a dependency that is down, such as an open circuit) is not
    dead-lettered: the message is read again after a pause. Each message is handled under its event_id as the
    correlation id of the log lines. `commit=False` is for a replica's own state feed (a group per replica)."""
    import time

    from confluent_kafka import Consumer, TopicPartition

    from crewops.common.logs import correlation

    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": offset_reset,
        }
    )
    consumer.subscribe(topics)
    try:
        while not stop():
            msg = consumer.poll(1.0)
            if msg is None or msg.error():
                continue
            try:
                event = json.loads(msg.value())
                with correlation(str(event.get("event_id", "")) if isinstance(event, dict) else None):
                    handle(msg.topic(), event)
            except retry_on:
                consumer.seek(TopicPartition(msg.topic(), msg.partition(), msg.offset()))
                time.sleep(pause_s)
                continue
            except Exception as exc:  # noqa: BLE001 - a poison message must not stop the consumer
                if dlq is not None:
                    dlq_payload = {"error": str(exc), "topic": msg.topic(), "value": msg.value().decode()}
                    dlq.producer.produce(f"{msg.topic()}.dlq", value=json.dumps(dlq_payload).encode())
                    dlq.producer.poll(0)
            if commit:
                consumer.commit(msg)
    finally:
        consumer.close()
