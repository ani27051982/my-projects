"""Kafka worker: session totals in, risk signals out. Author: Animesh Kumar Dubey.

A message is acknowledged only after its signal is stored in MongoDB and published, or after it
was put on the dead letter topic because it cannot be read. Everything else is tried again, so
an outage delays signals and never loses one. Delivery is at least once: the signal ID comes
from the event ID, so a repeated event gives the same signal and consumers can drop it.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, ConsumerRecord
from aiokafka.errors import CommitFailedError, IllegalStateError, KafkaError
from pydantic import BaseModel, Field
from pymongo import MongoClient, ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import OperationFailure, PyMongoError

from ai_risk import metrics, telemetry
from ai_risk.config import Settings
from ai_risk.features import Session, SignalName
from ai_risk.model import RiskModel, build_signal

logger = logging.getLogger(__name__)

INPUT_TOPIC = "proctor.features.v1"
OUTPUT_TOPIC = "proctor.signal.generated.v1"
DEAD_LETTER_TOPIC = "proctor.features.dlq.v1"
GROUP_ID = "exam-ai-risk-v1"

ATTEMPTS_BEFORE_RESTART = 5
MAX_DELAY_SECONDS = 30.0
IDLE_CHECK_SECONDS = 10.0
CLOSE_SECONDS = 10.0
KAFKA_RETRY_MS = 500  # the default of 100 floods the log during an outage
MAX_ORIGINAL_CHARACTERS = 100_000
TRANSIENT = (KafkaError, PyMongoError, OSError, TimeoutError)
SIGNAL_NAMESPACE = uuid.UUID("6f0f7a0e-3b0c-5d43-9f0e-1f6b6f4e8a11")

Identifier = Annotated[str, Field(min_length=1, max_length=200)]


class SignalRequest(BaseModel):
    """What is needed to score a session, over HTTP and in the event payload alike."""

    attempt_id: Identifier
    active_signals: list[SignalName] = Field(max_length=10)
    session: Session


class FeaturesEvent(BaseModel):
    event_id: Identifier
    tenant_id: Identifier
    schema_version: Literal[1]
    payload: SignalRequest


def signal_id_for(event: FeaturesEvent) -> str:
    return str(uuid.uuid5(SIGNAL_NAMESPACE, f"{event.tenant_id}/{event.event_id}"))


def envelope(
    event_id: str, tenant_id: str | None, aggregate_id: str, topic: str, payload: dict[str, Any]
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "tenant_id": tenant_id,
        "aggregate_id": aggregate_id,
        "event_type": topic,
        "schema_version": 1,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }


def score_event(model: RiskModel, raw: bytes) -> tuple[FeaturesEvent, dict[str, Any]]:
    """Read one message and return it with the signal envelope to publish."""
    event = FeaturesEvent.model_validate_json(raw)
    signal_id = signal_id_for(event)
    request = event.payload
    started = time.perf_counter()
    signal = build_signal(
        model, request.attempt_id, request.active_signals, request.session, signal_id
    )
    metrics.SCORING_SECONDS.observe(time.perf_counter() - started)
    return event, envelope(signal_id, event.tenant_id, request.attempt_id, OUTPUT_TOPIC, signal)


def dead_letter(message: ConsumerRecord, error: Exception) -> dict[str, Any]:
    source = f"{message.topic}/{message.partition}/{message.offset}"
    original = (message.value or b"").decode("utf-8", errors="replace")
    payload = {
        "error_type": type(error).__name__,
        "original": original[:MAX_ORIGINAL_CHARACTERS],
        "source": source,
    }
    event_id = str(uuid.uuid5(SIGNAL_NAMESPACE, source))
    return envelope(event_id, None, source, DEAD_LETTER_TOPIC, payload)


class SignalStore:
    """The `risk_signals` collection. Its calls block, so the worker runs them in a thread."""

    def __init__(self, collection: Collection, retention_days: int) -> None:
        self.collection = collection
        self.expire_after = retention_days * 24 * 3600

    def prepare(self) -> None:
        """Have MongoDB delete signals after the retention time, also when that was changed."""
        try:
            self.collection.create_index("created_at", expireAfterSeconds=self.expire_after)
        except OperationFailure as error:
            if error.code != 85:  # IndexOptionsConflict: the index has another retention time
                raise
            self.collection.database.command(
                "collMod",
                self.collection.name,
                index={
                    "keyPattern": {"created_at": 1},
                    "expireAfterSeconds": self.expire_after,
                },
            )
        self.collection.create_index([("tenant_id", 1), ("attempt_id", 1)])

    def save(self, source_event_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """Store the event once and return the stored one, which may be from an earlier try."""
        stored = self.collection.find_one_and_update(
            {"_id": event["event_id"]},
            {
                "$setOnInsert": {
                    "tenant_id": event["tenant_id"],
                    "attempt_id": event["aggregate_id"],
                    "source_event_id": source_event_id,
                    "created_at": datetime.now(UTC),
                    "event": event,
                }
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return stored["event"]


class SignalWorker:
    """Runs until cancelled and starts over after any failure, also at the first start."""

    def __init__(self, settings: Settings, model: RiskModel) -> None:
        self.settings = settings
        self.model = model
        self._running = False
        self._failures = 0  # in a row, without a message handled or an idle check in between

    @property
    def running(self) -> bool:
        return self._running

    @running.setter
    def running(self, value: bool) -> None:
        self._running = value
        metrics.WORKER_RUNNING.set(value)

    async def run(self) -> None:
        while True:
            try:
                await self._consume()
            except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001
                # When a broker goes away, aiokafka can raise CancelledError although nobody
                # cancelled the worker. Taking that at its word would end the worker for good.
                if self_cancelled():
                    raise
                self._failures += 1
                logger.warning("signal worker stopped, restarting: %s", type(error).__name__)
            finally:
                self.running = False
            metrics.WORKER_RESTARTS.inc()
            await asyncio.sleep(backoff(self._failures))

    async def _consume(self) -> None:
        connection = self.settings.kafka_connection()
        consumer = AIOKafkaConsumer(
            INPUT_TOPIC,
            **connection,
            group_id=GROUP_ID,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            metadata_max_age_ms=30_000,  # notice a topic soon after it was first created
            retry_backoff_ms=KAFKA_RETRY_MS,
        )
        producer = AIOKafkaProducer(
            **connection,
            enable_idempotence=True,
            retry_backoff_ms=KAFKA_RETRY_MS,
        )
        mongo: MongoClient = MongoClient(
            self.settings.mongodb_uri,
            serverSelectionTimeoutMS=3000,
            socketTimeoutMS=10_000,
        )
        store = SignalStore(
            mongo[self.settings.mongodb_database]["risk_signals"], self.settings.retention_days
        )
        try:
            await asyncio.to_thread(store.prepare)
            await producer.start()
            await consumer.start()
            self.running = True
            while True:
                batches = await consumer.getmany(
                    timeout_ms=int(IDLE_CHECK_SECONDS * 1000), max_records=100
                )
                if not batches:
                    await consumer.topics()  # raises when no broker answers
                try:
                    for partition, messages in batches.items():
                        for message in messages:
                            with telemetry.message_span(message.topic, message.headers):
                                await self.handle(message, store, producer)
                            await consumer.commit({partition: message.offset + 1})
                except (CommitFailedError, IllegalStateError):
                    # The partition moved to another replica, which starts at the last commit.
                    logger.info("partitions were reassigned, dropping the rest of the batch")
                self._failures = 0
        finally:
            await close(consumer.stop())
            await close(producer.stop())
            await asyncio.to_thread(mongo.close)

    async def handle(
        self, message: ConsumerRecord, store: SignalStore, producer: AIOKafkaProducer
    ) -> None:
        """Return once the message is dealt with for good. Raise to have it delivered again."""
        try:
            event, result = score_event(self.model, message.value or b"")
        except Exception as error:  # noqa: BLE001 - no I/O here, so trying again cannot help
            letter = dead_letter(message, error)
            await with_retries(lambda: publish(producer, letter, message.key))
            metrics.UNREADABLE.labels(type(error).__name__).inc()
            logger.warning(
                "unreadable message moved to %s: %s", DEAD_LETTER_TOPIC, type(error).__name__
            )
            return

        async def store_and_publish() -> dict[str, Any]:
            stored = await asyncio.to_thread(store.save, event.event_id, result)
            await publish(producer, stored, stored["aggregate_id"].encode())
            return stored

        stored = await with_retries(store_and_publish)
        count_signal(stored["payload"], "kafka")


async def publish(producer: AIOKafkaProducer, event: dict[str, Any], key: bytes | None) -> None:
    await producer.send_and_wait(
        event["event_type"],
        json.dumps(event).encode(),
        key=key,
        headers=telemetry.outgoing_headers(),
    )


def self_cancelled() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


async def close(step: Coroutine[Any, Any, None]) -> None:
    """Close a client without letting it raise or hang, since its broker may be gone."""
    task = asyncio.create_task(step)
    done, _ = await asyncio.wait({task}, timeout=CLOSE_SECONDS)
    if not done:
        task.cancel()
    elif not task.cancelled() and task.exception():
        logger.info("a client did not close cleanly: %s", type(task.exception()).__name__)


def backoff(failures: int) -> float:
    return min(0.5 * 2 ** max(failures - 1, 0), MAX_DELAY_SECONDS)


async def with_retries[T](step: Callable[[], Awaitable[T]]) -> T:
    """Try a step a few times. If it keeps failing, the worker reconnects and starts over."""
    for failures in range(1, ATTEMPTS_BEFORE_RESTART):
        try:
            return await step()
        except TRANSIENT as error:
            metrics.RETRIES.inc()
            logger.warning("retrying after %s", type(error).__name__)
            await asyncio.sleep(backoff(failures))
    return await step()


def count_signal(signal: dict[str, Any], source: str) -> None:
    metrics.SIGNALS.labels(
        str(signal["requires_human_review"]).lower(), signal["model_kind"], source
    ).inc()
