# Author: Animesh Kumar Dubey
"""Kafka clients for the background workers; TLS and SASL variables as in the Java API."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Protocol

from confluent_kafka import Consumer as KafkaConsumer
from confluent_kafka import Producer as KafkaProducer


class Message(Protocol):
    def error(self): ...
    def value(self) -> bytes | None: ...
    def key(self) -> bytes | None: ...
    def topic(self) -> str: ...


class Consumer(Protocol):
    def subscribe(self, topics: list[str], on_assign: Callable) -> None: ...
    def poll(self, timeout: float) -> Message | None: ...
    def commit(self, *, asynchronous: bool) -> object: ...
    def close(self) -> None: ...


class Producer(Protocol):
    def produce(self, topic: str, value: bytes, key: bytes | None, headers: dict) -> None: ...
    def flush(self, timeout: float) -> int: ...


def client_config(bootstrap: str, env: dict[str, str] | None = None) -> dict:
    env = dict(os.environ) if env is None else env
    config: dict = {
        "bootstrap.servers": bootstrap,
        "security.protocol": env.get("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
    }
    if config["security.protocol"].startswith("SASL"):
        config["sasl.mechanism"] = env.get("KAFKA_SASL_MECHANISM", "PLAIN")
        config["sasl.username"] = env.get("KAFKA_SASL_USERNAME", "")
        config["sasl.password"] = env.get("KAFKA_SASL_PASSWORD", "")
    return config


def consumer_config(bootstrap: str, group: str, env: dict[str, str] | None = None) -> dict:
    return {
        **client_config(bootstrap, env),
        "group.id": group,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
        # A topic that appears after the start is found within half a minute, not five.
        "topic.metadata.refresh.interval.ms": 30_000,
    }


def bootstrap_servers() -> str:
    return os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")


def consumer(group: str) -> Consumer:
    return KafkaConsumer(consumer_config(bootstrap_servers(), group))


def producer() -> Producer:
    return KafkaProducer({**client_config(bootstrap_servers()), "enable.idempotence": True})


def send_and_wait(client: Producer, topic: str, value: bytes, key: bytes | None, **headers) -> None:
    """Send one message; raises RuntimeError when the broker did not take it in time."""
    client.produce(topic, value=value, key=key, headers=headers)
    if client.flush(10.0) > 0:
        raise RuntimeError(f"Kafka did not accept a message for {topic}")
