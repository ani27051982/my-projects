# Author: Animesh Kumar Dubey
"""The worker against a real Kafka and MongoDB.

Runs when KAFKA_BOOTSTRAP_SERVERS_TEST and MONGODB_URI_TEST are set and is skipped otherwise.
MONGODB_URI_TEST must reach a single server, for example mongodb://localhost:27017.
"""

import asyncio
import json
import os
import uuid
from contextlib import suppress

import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from pymongo import MongoClient
from pymongo.uri_parser import parse_uri

from ai_risk.config import Settings
from ai_risk.consumer import DEAD_LETTER_TOPIC, GROUP_ID, INPUT_TOPIC, OUTPUT_TOPIC, SignalWorker
from tests.conftest import ALL_SIGNALS, session

BROKER = os.getenv("KAFKA_BOOTSTRAP_SERVERS_TEST", "")
MONGO = os.getenv("MONGODB_URI_TEST", "")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (BROKER and MONGO), reason="needs a real Kafka and MongoDB"),
]


class MongoLink:
    """A TCP relay in front of MongoDB that a test can cut and restore."""

    def __init__(self):
        self.target = parse_uri(MONGO)["nodelist"][0]
        self.server, self.port, self.writers = None, 0, set()

    async def restore(self):
        self.server = await asyncio.start_server(self._relay, "127.0.0.1", self.port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def cut(self):
        self.server.close()
        for writer in list(self.writers):
            writer.transport.abort()

    async def _relay(self, reader, writer):
        upstream_reader, upstream_writer = await asyncio.open_connection(*self.target)
        self.writers |= {writer, upstream_writer}

        async def copy(source, sink):
            with suppress(OSError):
                while data := await source.read(65536):
                    sink.write(data)
                    await sink.drain()
            sink.close()

        await asyncio.gather(copy(reader, upstream_writer), copy(upstream_reader, writer))
        self.writers -= {writer, upstream_writer}


class Stack:
    def __init__(self, link, collection, producer, outputs):
        self.link, self.collection = link, collection
        self.producer, self.outputs = producer, outputs
        self.run_id = uuid.uuid4().hex[:8]
        self.worker = None
        self.received = {OUTPUT_TOPIC: [], DEAD_LETTER_TOPIC: []}

    async def send(self, value: bytes | dict) -> None:
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        await self.producer.send_and_wait(INPUT_TOPIC, raw, key=b"attempt")

    def event(self, name: str) -> dict:
        return {
            "event_id": f"{self.run_id}-{name}",
            "tenant_id": "tenant-1",
            "aggregate_id": f"attempt-{self.run_id}",
            "event_type": INPUT_TOPIC,
            "schema_version": 1,
            "occurred_at": "2026-12-20T10:00:00Z",
            "payload": {
                "attempt_id": f"attempt-{self.run_id}",
                "exam_id": "exam-1",
                "window_sequence": 1,
                "active_signals": ALL_SIGNALS,
                "session": session(multiple_faces_seconds=300),
            },
        }

    async def receive(self, topic: str, count: int, timeout: float = 30) -> list[dict]:
        """Take `count` of this test's messages from a topic, waiting for them if needed."""
        waiting = self.received[topic]
        async with asyncio.timeout(timeout):
            while len(waiting) < count:
                message = await self.outputs.getone()
                if self.run_id.encode() in message.value:
                    self.received[message.topic].append(json.loads(message.value))
        taken, self.received[topic] = waiting[:count], waiting[count:]
        return taken

    def documents(self) -> list[dict]:
        return list(self.collection.find({"attempt_id": f"attempt-{self.run_id}"}))

    async def lag(self) -> int:
        """Messages of the input topic that the worker has not acknowledged."""
        consumer = AIOKafkaConsumer(bootstrap_servers=BROKER, group_id=GROUP_ID)
        await consumer.start()
        try:
            partition = TopicPartition(INPUT_TOPIC, 0)
            end = (await consumer.end_offsets([partition]))[partition]
            return end - (await consumer.committed(partition) or 0)
        finally:
            await consumer.stop()


@pytest.fixture
async def stack(released_model):
    admin = AIOKafkaAdminClient(bootstrap_servers=BROKER)
    await admin.start()
    for topic in (INPUT_TOPIC, OUTPUT_TOPIC, DEAD_LETTER_TOPIC):
        with suppress(TopicAlreadyExistsError):
            await admin.create_topics([NewTopic(topic, 1, 1)])
    await admin.close()

    link = MongoLink()
    await link.restore()
    database = f"ai_risk_test_{uuid.uuid4().hex[:8]}"
    mongo = MongoClient(MONGO, directConnection=True)
    producer = AIOKafkaProducer(bootstrap_servers=BROKER)
    outputs = AIOKafkaConsumer(OUTPUT_TOPIC, DEAD_LETTER_TOPIC, bootstrap_servers=BROKER)
    await producer.start()
    await outputs.start()
    await outputs.seek_to_end()
    stack = Stack(link, mongo[database]["risk_signals"], producer, outputs)
    settings = Settings(
        consumer_enabled=True,
        kafka_bootstrap=BROKER,
        mongodb_uri=f"mongodb://127.0.0.1:{link.port}/?directConnection=true",
        mongodb_database=database,
        retention_days=3,
    )
    stack.worker = SignalWorker(settings, released_model)
    task = asyncio.create_task(stack.worker.run())
    try:
        yield stack
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await producer.stop()
        await outputs.stop()
        await link.cut()
        mongo.drop_database(database)
        mongo.close()


async def wait_until(condition, timeout=30):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.05)


async def test_a_poison_message_does_not_hold_up_the_next_one(stack):
    await stack.send(f"not json {stack.run_id}".encode())
    await stack.send(stack.event("good"))
    [letter] = await stack.receive(DEAD_LETTER_TOPIC, 1)
    assert letter["payload"]["original"] == f"not json {stack.run_id}"
    [signal] = await stack.receive(OUTPUT_TOPIC, 1)
    assert signal["payload"]["requires_human_review"] is True
    assert signal["payload"]["model_kind"] == "additive"
    [document] = stack.documents()
    assert document["event"] == signal
    await asyncio.sleep(0.5)
    assert await stack.lag() == 0


async def test_a_repeated_event_is_stored_once_and_keeps_its_id(stack):
    for name in ("one", "one", "two"):
        await stack.send(stack.event(name))
    first, second, other = await stack.receive(OUTPUT_TOPIC, 3)
    assert first == second
    assert other["event_id"] != first["event_id"]
    assert len(stack.documents()) == 2


@pytest.mark.regression
@pytest.mark.parametrize("codec", ["gzip", "snappy", "lz4", "zstd"])
async def test_compressed_messages_are_read(stack, codec):
    producer = AIOKafkaProducer(bootstrap_servers=BROKER, compression_type=codec)
    await producer.start()
    try:
        await producer.send_and_wait(INPUT_TOPIC, json.dumps(stack.event(codec)).encode())
    finally:
        await producer.stop()
    assert await stack.receive(OUTPUT_TOPIC, 1)


async def test_a_mongodb_outage_delays_signals_and_loses_none(stack):
    await stack.send(stack.event("before"))
    await stack.receive(OUTPUT_TOPIC, 1)
    await stack.link.cut()
    await stack.send(stack.event("during-1"))
    await stack.send(stack.event("during-2"))
    # Longer than the retries in place, so the worker also gives up its connection.
    await wait_until(lambda: not stack.worker.running, timeout=60)
    assert len(stack.documents()) == 1
    assert await stack.lag() == 2
    await stack.link.restore()
    signals = await stack.receive(OUTPUT_TOPIC, 2, timeout=60)
    assert len({signal["event_id"] for signal in signals}) == 2
    assert stack.worker.running
    sources = {document["source_event_id"] for document in stack.documents()}
    assert sources == {f"{stack.run_id}-{name}" for name in ("before", "during-1", "during-2")}


async def test_signals_expire_after_the_retention_time(stack):
    await wait_until(lambda: stack.worker.running)
    indexes = stack.collection.index_information()
    assert indexes["created_at_1"]["expireAfterSeconds"] == 3 * 86400
