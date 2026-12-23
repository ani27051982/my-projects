# Author: Animesh Kumar Dubey
"""The worker against stand-ins. tests/integration/test_worker.py uses a real broker."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from aiokafka.errors import CommitFailedError, KafkaConnectionError, UnsupportedCodecError
from prometheus_client import REGISTRY
from pymongo.errors import AutoReconnect, OperationFailure

from ai_risk import consumer as worker_module
from ai_risk.config import Settings
from ai_risk.consumer import (
    DEAD_LETTER_TOPIC,
    INPUT_TOPIC,
    OUTPUT_TOPIC,
    SignalStore,
    SignalWorker,
    backoff,
    score_event,
)
from ai_risk.model import RulesModel
from tests.conftest import ALL_SIGNALS, session

pytestmark = pytest.mark.unit


def features_event(event_id="event-1", **changes) -> dict:
    return {
        "event_id": event_id,
        "tenant_id": "tenant-1",
        "aggregate_id": "attempt-1",
        "event_type": INPUT_TOPIC,
        "schema_version": 1,
        "occurred_at": "2026-12-20T10:00:00Z",
        "payload": {
            "attempt_id": "attempt-1",
            "exam_id": "exam-1",
            "window_sequence": 4,
            "active_signals": ALL_SIGNALS,
            "session": session(),
        },
        **changes,
    }


def record(value, offset=0):
    raw = json.dumps(value).encode() if isinstance(value, dict) else value
    return SimpleNamespace(
        topic=INPUT_TOPIC, partition=0, offset=offset, key=b"k", value=raw, headers=()
    )


class FakeCollection:
    """Keeps documents in a dict and fails as often as told."""

    def __init__(self, failures=0):
        self.documents, self.failures = {}, failures

    def create_index(self, *args, **options):
        pass

    def find_one_and_update(self, query, update, **options):
        if self.failures:
            self.failures -= 1
            raise AutoReconnect("no primary")
        assert options["upsert"]
        return self.documents.setdefault(query["_id"], update["$setOnInsert"])


class FakeMongo:
    def __init__(self, collection):
        self.collection = collection

    def __getitem__(self, database):
        return {"risk_signals": self.collection}

    def close(self):
        pass


class Broker:
    """A one-partition log with a committed offset, shared by the fake clients."""

    def __init__(self, *values):
        self.log = [record(value, offset) for offset, value in enumerate(values)]
        self.committed = 0
        self.published = []
        self.start_failures = 0
        self.publish_failures = 0
        self.commit_failures = 0
        self.idle_failures = 0
        self.stray_cancels = 0
        self.close_error = None
        self.fetch_failures = 0
        self.hang_on_close = False
        self.starts = 0

    def consumer(self, topic, **options):
        assert topic == INPUT_TOPIC
        assert options["auto_offset_reset"] == "earliest"
        assert options["enable_auto_commit"] is False
        return FakeConsumer(self)

    def producer(self, **options):
        return FakeProducer(self)

    def events(self, topic):
        return [json.loads(value) for t, value, _ in self.published if t == topic]


class FakeConsumer:
    def __init__(self, broker):
        self.broker, self.position = broker, broker.committed

    async def start(self):
        self.broker.starts += 1
        if self.broker.start_failures:
            self.broker.start_failures -= 1
            raise KafkaConnectionError("no broker")

    async def stop(self):
        if self.broker.close_error:
            error, self.broker.close_error = self.broker.close_error, None
            raise error
        if self.broker.hang_on_close:
            self.broker.hang_on_close = False
            await asyncio.Event().wait()

    async def topics(self):
        if self.broker.stray_cancels:
            self.broker.stray_cancels -= 1
            raise asyncio.CancelledError
        if self.broker.idle_failures:
            self.broker.idle_failures -= 1
            raise KafkaConnectionError("broker went away")
        return {INPUT_TOPIC}

    async def getmany(self, timeout_ms, max_records):
        await asyncio.sleep(0)
        if self.broker.fetch_failures:
            self.broker.fetch_failures -= 1
            raise UnsupportedCodecError("no codec")
        batch = self.broker.log[self.position :]
        self.position = len(self.broker.log)
        return {"partition-0": batch} if batch else {}

    async def commit(self, offsets):
        if self.broker.commit_failures:
            self.broker.commit_failures -= 1
            self.position = self.broker.committed
            raise CommitFailedError()
        self.broker.committed = offsets["partition-0"]


class FakeProducer:
    def __init__(self, broker):
        self.broker = broker

    async def start(self):
        pass

    async def stop(self):
        pass

    async def send_and_wait(self, topic, value, key, headers):
        if self.broker.publish_failures:
            self.broker.publish_failures -= 1
            raise KafkaConnectionError("not sent")
        self.broker.published.append((topic, value, key))


@pytest.fixture
def run_worker(monkeypatch):
    """Run the real worker on a fake broker until every message is committed."""

    async def run(broker, collection=None, until=None, backoff=lambda failures: 0):
        collection = collection if collection is not None else FakeCollection()
        monkeypatch.setattr(worker_module, "MongoClient", lambda *_, **__: FakeMongo(collection))
        monkeypatch.setattr(worker_module, "AIOKafkaConsumer", broker.consumer)
        monkeypatch.setattr(worker_module, "AIOKafkaProducer", broker.producer)
        monkeypatch.setattr(worker_module, "backoff", backoff)
        worker = SignalWorker(Settings(), RulesModel())
        task = asyncio.create_task(worker.run())
        done = until or (lambda: broker.committed == len(broker.log))
        async with asyncio.timeout(5):
            while not (done() and worker.running):
                await asyncio.sleep(0.001)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert worker.running is False
        return collection

    return run


async def test_an_event_becomes_a_signal_in_the_contract_envelope(run_worker):
    broker = Broker(features_event())
    collection = await run_worker(broker)
    [event] = broker.events(OUTPUT_TOPIC)
    assert set(event) == {
        "event_id",
        "tenant_id",
        "aggregate_id",
        "event_type",
        "schema_version",
        "occurred_at",
        "payload",
    }
    assert event["tenant_id"] == "tenant-1"
    assert event["aggregate_id"] == event["payload"]["attempt_id"] == "attempt-1"
    assert event["event_type"] == OUTPUT_TOPIC
    assert broker.published[0][2] == b"attempt-1"
    stored = collection.documents[event["event_id"]]
    assert stored["event"] == event
    assert stored["source_event_id"] == "event-1"
    assert stored["created_at"].tzinfo is not None


@pytest.mark.regression
async def test_bad_messages_go_to_the_dead_letter_topic_and_do_not_stop_the_worker(run_worker):
    bad = [
        b"not json",
        b"\xff\xfe",
        b"[" * 100_000,
        None,
        {"event_id": "old", "tenant_id": "t", "schema_version": 1, "features": {}},
        features_event(schema_version=2),
        b'{"event_id": "x", "tenant_id": "t", "schema_version": 1, "payload": {"attempt_id": "a",'
        b' "active_signals": [], "session": {"observed_seconds": NaN}}}',
    ]
    broker = Broker(*bad, features_event())
    await run_worker(broker)
    letters = broker.events(DEAD_LETTER_TOPIC)
    assert len(letters) == len(bad)
    assert letters[0]["payload"] == {
        "error_type": "ValidationError",
        "original": "not json",
        "source": f"{INPUT_TOPIC}/0/0",
    }
    assert len(letters[2]["payload"]["original"]) == worker_module.MAX_ORIGINAL_CHARACTERS
    assert letters[3]["payload"]["original"] == ""
    assert len({letter["event_id"] for letter in letters}) == len(bad)
    assert len(broker.events(OUTPUT_TOPIC)) == 1
    assert broker.committed == len(broker.log)


@pytest.mark.regression
async def test_a_repeated_event_gives_the_same_signal_once(run_worker):
    broker = Broker(features_event(), features_event(), features_event("event-2"))
    collection = await run_worker(broker)
    first, second, other = broker.events(OUTPUT_TOPIC)
    assert first == second  # published again, so nothing is lost if the first try was cut off
    assert other["event_id"] != first["event_id"]
    assert len(collection.documents) == 2


def test_the_same_event_id_of_another_tenant_is_another_signal():
    ids = set()
    for tenant in ("tenant-1", "tenant-2"):
        raw = json.dumps(features_event(tenant_id=tenant)).encode()
        ids.add(score_event(RulesModel(), raw)[1]["event_id"])
    assert len(ids) == 2


def retries():
    return REGISTRY.get_sample_value("ai_risk_retries_total")


@pytest.mark.regression
async def test_a_short_outage_is_retried_in_place(run_worker):
    before = retries()
    broker = Broker(features_event(), features_event("event-2"))
    broker.publish_failures = 2
    collection = await run_worker(broker, FakeCollection(failures=2))
    assert len(broker.events(OUTPUT_TOPIC)) == 2
    assert len(collection.documents) == 2
    assert broker.starts == 1
    assert retries() == before + 4


@pytest.mark.regression
async def test_a_long_outage_restarts_the_worker_and_loses_nothing(run_worker):
    broker = Broker(b"poison", features_event(), features_event("event-2"))
    broker.start_failures = 3
    collection = await run_worker(broker, FakeCollection(failures=12))
    assert [e["event_id"] for e in broker.events(OUTPUT_TOPIC)] == list(collection.documents)
    assert len(collection.documents) == 2
    assert broker.starts > 4


async def test_an_idle_worker_notices_that_the_broker_is_gone(run_worker):
    broker = Broker()
    broker.idle_failures = 1
    await run_worker(broker, until=lambda: broker.starts == 2)


@pytest.mark.regression
@pytest.mark.parametrize(
    "close_error", [None, KafkaConnectionError("gone"), asyncio.CancelledError()]
)
async def test_a_stray_cancellation_from_the_kafka_client_does_not_end_the_worker(
    run_worker, close_error
):
    """Seen with a real broker: aiokafka raised CancelledError and the worker was gone."""
    broker = Broker()
    broker.stray_cancels = 1
    broker.close_error = close_error
    await run_worker(broker, until=lambda: broker.starts == 2)


@pytest.mark.regression
async def test_a_client_that_hangs_on_closing_does_not_block_the_restart(run_worker, monkeypatch):
    monkeypatch.setattr(worker_module, "CLOSE_SECONDS", 0.01)
    broker = Broker()
    broker.idle_failures = 1
    broker.hang_on_close = True
    await run_worker(broker, until=lambda: broker.starts == 2)


async def test_a_reassigned_partition_is_not_a_failure(run_worker):
    broker = Broker(features_event(), features_event("event-2"))
    broker.commit_failures = 1
    collection = await run_worker(broker)
    assert broker.starts == 1
    assert len(collection.documents) == 2


async def test_an_unexpected_error_restarts_the_worker(run_worker, monkeypatch):
    broker = Broker(features_event())
    real, calls = worker_module.publish, []

    async def flaky(producer, event, key):
        calls.append(event)
        if len(calls) == 1:
            raise RuntimeError("a bug")
        await real(producer, event, key)

    monkeypatch.setattr(worker_module, "publish", flaky)
    await run_worker(broker)
    assert broker.starts == 2
    assert len(broker.events(OUTPUT_TOPIC)) == 1


@pytest.mark.regression
async def test_waits_grow_while_every_start_ends_in_a_failure(run_worker):
    """A batch that cannot be fetched fails after each successful connection."""
    broker, failures = Broker(features_event()), []
    broker.fetch_failures = 4
    await run_worker(broker, backoff=lambda count: failures.append(count) or 0)
    assert failures == [1, 2, 3, 4]


def test_backoff_grows_to_a_limit():
    assert [backoff(n) for n in (0, 1, 2, 3)] == [0.5, 0.5, 1, 2]
    assert backoff(1000) == 30


class IndexedCollection:
    name = "risk_signals"

    def __init__(self, code):
        self.code, self.commands = code, []
        self.database = SimpleNamespace(command=lambda *a, **k: self.commands.append((a, k)))

    def create_index(self, keys, **options):
        if options and self.code:
            raise OperationFailure("index", self.code)


def test_a_changed_retention_time_updates_the_index():
    collection = IndexedCollection(85)
    SignalStore(collection, retention_days=7).prepare()
    [(arguments, options)] = collection.commands
    assert arguments == ("collMod", "risk_signals")
    assert options["index"]["expireAfterSeconds"] == 7 * 86400


def test_other_index_errors_are_not_hidden():
    with pytest.raises(OperationFailure):
        SignalStore(IndexedCollection(13), retention_days=7).prepare()
