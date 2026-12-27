"""Creates the Kafka topics: one per schema in contracts/events, each with a .dlq twin.

For a broker that has no other step for it (Amazon MSK creates no topics by itself). Compose uses
deploy/compose/kafka/create-topics.sh, Azure and Google Cloud their Terraform. Topics that exist are left alone."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from crewops.common import contracts
from crewops.common.kafka_security import client_config

RETENTION_MS = 7 * 24 * 3600 * 1000
# risk-engine and recovery-solver build their copy of the roster from every change, so these are kept for good.
KEEP_ALL = "roster.changed.v1"


def create_topics(bootstrap: str, partitions: int = 3, replicas: int = -1, admin: Any = None) -> dict[str, list[str]]:
    """Returns the names created and the names that were there. replicas -1 is the broker's own default."""
    from confluent_kafka import KafkaError, KafkaException
    from confluent_kafka.admin import AdminClient, NewTopic

    if admin is None:
        admin = AdminClient({"bootstrap.servers": bootstrap, **client_config()})
    admin.poll(5.0)  # serves the token callback of AWS_MSK_IAM before the first request
    wanted = [
        NewTopic(
            name,
            num_partitions=partitions,
            replication_factor=replicas,
            config={"retention.ms": "-1" if name == KEEP_ALL else str(RETENTION_MS)},
        )
        for topic in contracts.topics()
        for name in (topic, f"{topic}.dlq")
    ]
    out: dict[str, list[str]] = {"created": [], "existing": []}
    for name, future in admin.create_topics(wanted, request_timeout=30.0).items():
        try:
            future.result()
            out["created"].append(name)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
            out["existing"].append(name)
    return out
