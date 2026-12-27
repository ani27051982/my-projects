"""A small event bus: Kafka in production, an in-memory bus in tests and local runs."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from crewops.common import contracts
from crewops.common.kafka_security import client_config
from crewops.common.telemetry import Metrics

log = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], None]
READ_ERROR_LOG_S = 60.0  # the same refusal comes back at every poll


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


class DeliveryError(RuntimeError):
    """The broker did not confirm a message in time. The same message may go through later, so a consumer reads its
    input again instead of committing it."""


class KafkaBus:
    """confluent-kafka producer with idempotence on; every payload is checked against its contract. `publish` and
    `send` return only when the broker has confirmed the message, so whoever commits an input or saves a "done" key
    afterwards cannot lose the result."""

    def __init__(self, bootstrap: str, timeout_s: float = 10.0, producer: Any = None) -> None:
        if producer is None:
            from confluent_kafka import Producer

            producer = Producer(
                {
                    "bootstrap.servers": bootstrap,
                    "enable.idempotence": True,
                    "acks": "all",
                    "linger.ms": 0,
                    "delivery.timeout.ms": int(timeout_s * 1000),
                    **client_config(),
                }
            )
        self.producer = producer
        self.timeout_s = timeout_s

    def publish(self, topic: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        event = envelope(payload)
        contracts.validate(topic, event)
        self.send(topic, json.dumps(event).encode(), key.encode())
        return event

    def send(self, topic: str, value: bytes, key: bytes | None = None) -> None:
        """Raises DeliveryError when the broker does not confirm in time, ValueError when it never will."""
        from confluent_kafka import KafkaError, KafkaException

        def refused(error: Any) -> Exception:
            return (ValueError if error.code() == KafkaError.MSG_SIZE_TOO_LARGE else DeliveryError)(f"{topic}: {error}")

        answer: list[Any] = []
        try:
            self.producer.produce(topic, key=key, value=value, on_delivery=lambda err, msg: answer.append(err))
        except BufferError as exc:
            raise DeliveryError(f"{topic}: {exc}") from exc
        except KafkaException as exc:  # the client's own checks, such as the size limit
            raise refused(exc.args[0]) from exc
        deadline = time.monotonic() + self.timeout_s + 1.0
        while not answer and time.monotonic() < deadline:
            self.producer.poll(0.05)
        if not answer:
            raise DeliveryError(f"{topic}: no answer from the broker in {self.timeout_s:g}s")
        if answer[0] is not None:
            raise refused(answer[0])


def bus_from_env() -> Bus:
    """KafkaBus when KAFKA_BOOTSTRAP is set (as in Compose and Kubernetes), else an in-memory bus."""
    import os

    bootstrap = os.environ.get("KAFKA_BOOTSTRAP", "")
    if bootstrap:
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
    metrics: Metrics | None = None,
) -> None:
    """Consume with manual commits (after the handler returns); a message that fails goes to <topic>.dlq with the
    error. A failure listed in `retry_on` (a dependency that is down, such as an open circuit) is not
    dead-lettered: the message is read again after a pause. The same holds when the broker did not take the
    handler's result or the dead letter. Each message is handled under its event_id as the
    correlation id of the log lines.

    `commit=False` is for a replica's own state feed (a group per replica). It is read from the start at every start
    of every replica, so a message that fails there is logged and counted as `unreadable`, not dead-lettered.

    What the broker itself refuses, such as a topic or group this service has no right to, is counted as `read_error`
    and logged once a minute; the client keeps trying."""
    from confluent_kafka import Consumer, TopicPartition

    from crewops.common.logs import correlation

    def dead_letter(msg: Any, exc: Exception) -> None:
        if dlq is None:
            return
        value = (msg.value() or b"").decode("utf-8", "replace")
        body = json.dumps({"error": str(exc), "topic": msg.topic(), "value": value}).encode()
        try:
            dlq.send(f"{msg.topic()}.dlq", body)
        except ValueError as refused:
            log.error("no dead letter for %s offset %s: %s", msg.topic(), msg.offset(), refused)
            return
        if metrics is not None:
            metrics.count(msg.topic(), "dlq")

    def skip(msg: Any, exc: Exception) -> None:
        log.error("%s offset %s is left out of this replica's state: %s", msg.topic(), msg.offset(), exc)
        if metrics is not None:
            metrics.count(msg.topic(), "unreadable")

    logged: dict[tuple[Any, str], float] = {}

    def read_error(msg: Any) -> None:
        error, now = msg.error(), time.monotonic()
        topic = msg.topic() or group
        if metrics is not None:
            metrics.count(topic, "read_error")
        if now - logged.get((error.code(), topic), -READ_ERROR_LOG_S) >= READ_ERROR_LOG_S:
            logged[(error.code(), topic)] = now
            log.error("group %s cannot read %s: %s", group, topic, error)

    failed = dead_letter if commit else skip
    if metrics is not None and commit:
        for topic in topics:
            metrics.count(topic, "dlq", 0)
    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": offset_reset,
            **client_config(),
        }
    )
    consumer.subscribe(topics)
    try:
        while not stop():
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                read_error(msg)
                continue
            try:
                try:
                    event = json.loads(msg.value() or b"")
                    with correlation(str(event.get("event_id", "")) if isinstance(event, dict) else None):
                        handle(msg.topic(), event)
                except (DeliveryError, *retry_on):
                    raise
                except Exception as exc:  # noqa: BLE001 - a poison message must not stop the consumer
                    failed(msg, exc)
            except (DeliveryError, *retry_on) as exc:
                log.warning("%s offset %s is read again in %gs: %s", msg.topic(), msg.offset(), pause_s, exc)
                consumer.seek(TopicPartition(msg.topic(), msg.partition(), msg.offset()))
                time.sleep(pause_s)
                continue
            if commit:
                consumer.commit(msg)
    finally:
        consumer.close()
