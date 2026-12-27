# Author: Animesh Kumar Dubey
"""The Kafka side of the bus with a fake client: a result counts as sent only when the broker has confirmed it, an
input is committed only after that, and a message nobody can read ends in the dead-letter topic."""

from __future__ import annotations

import json
from types import SimpleNamespace

import confluent_kafka
import pytest

from crewops.common import bus as bus_module
from crewops.common import consumers as cs
from crewops.common.bus import DeliveryError, KafkaBus, bus_from_env, consume_forever
from crewops.common.telemetry import Metrics

LOAD = {
    "event_id": "e-1",
    "occurred_at": "2026-06-01T12:00:00+00:00",
    "notam_id": "A1/26",
    "station": "KJFK",
    "text": "t",
}


class FakeError:
    def __init__(self, code, text="refused"):
        self._code, self._text = code, text

    def code(self):
        return self._code

    def __str__(self):
        return self._text


class FakeProducer:
    """Answers each message on the next poll; `errors` holds what the broker says, first message first."""

    def __init__(self, errors=(), silent=False):
        self.errors, self.silent = list(errors), silent
        self.sent, self._waiting = [], []

    def produce(self, topic, key=None, value=None, on_delivery=None):
        self._waiting.append((topic, key, value, on_delivery))

    def poll(self, timeout=0):
        if self.silent:
            return 0
        done, self._waiting = self._waiting, []
        for topic, key, value, callback in done:
            error = self.errors.pop(0) if self.errors else None
            if error is None:
                self.sent.append((topic, key, json.loads(value)))
            if callback is not None:
                callback(error, None)
        return len(done)


class Message:
    def __init__(self, value, offset, topic="notam.raw.v1", error=None):
        self._value, self._offset, self._topic, self._error = value, offset, topic, error

    def value(self):
        return self._value

    def error(self):
        return self._error

    def topic(self):
        return self._topic

    def partition(self):
        return 0

    def offset(self):
        return self._offset


class FakeConsumer:
    """One partition: poll reads on from the position, seek moves it, commit is recorded."""

    values: list = []

    def __init__(self, config):
        self.config, self.position, self.commits, self.closed = config, 0, [], False
        FakeConsumer.last = self

    def subscribe(self, topics):
        self.topics = topics

    def poll(self, timeout):
        if self.position >= len(self.values):
            return None
        self.position += 1
        if isinstance(self.values[self.position - 1], Message):
            return self.values[self.position - 1]
        return Message(self.values[self.position - 1], self.position - 1)

    def seek(self, part):
        self.position = part.offset

    def commit(self, msg):
        self.commits.append(msg.offset())

    def close(self):
        self.closed = True


def run(monkeypatch, values, handle, polls=6, **options):
    """Read `values` with the real loop and give the fake consumer back."""
    monkeypatch.setattr(confluent_kafka, "Consumer", FakeConsumer)
    monkeypatch.setattr(FakeConsumer, "values", values)
    left = iter(range(polls))
    consume_forever(
        "k:9092", "g", ["notam.raw.v1"], handle, stop=lambda: next(left, None) is None, pause_s=0, **options
    )
    assert FakeConsumer.last.closed
    return FakeConsumer.last


def test_publish_returns_only_after_the_broker_confirmed():
    producer = FakeProducer()
    event = KafkaBus("k:9092", producer=producer).publish("notam.raw.v1", "A1/26", LOAD)
    assert producer.sent == [("notam.raw.v1", b"A1/26", event)]


def test_a_refused_or_unanswered_message_is_an_error():
    timed_out = FakeError(confluent_kafka.KafkaError._MSG_TIMED_OUT, "timed out")
    with pytest.raises(DeliveryError, match="timed out"):
        KafkaBus("k:9092", producer=FakeProducer([timed_out])).publish("notam.raw.v1", "A1/26", LOAD)
    with pytest.raises(DeliveryError, match="no answer"):
        KafkaBus("k:9092", producer=FakeProducer(silent=True), timeout_s=0.01).publish("notam.raw.v1", "A1/26", LOAD)


def test_a_full_send_queue_is_an_error_too():
    class Full(FakeProducer):
        def produce(self, *args, **kwargs):
            raise BufferError("queue full")

    with pytest.raises(DeliveryError, match="queue full"):
        KafkaBus("k:9092", producer=Full()).send("notam.raw.v1", b"1")


def test_a_consumer_without_a_dead_letter_producer_passes_the_message(monkeypatch):
    assert run(monkeypatch, [b"\xff"], lambda t, e: None).commits == [0]


def test_the_environment_picks_the_bus(monkeypatch):
    made = []
    monkeypatch.setattr(confluent_kafka, "Producer", lambda config: made.append(config))
    monkeypatch.setenv("KAFKA_BOOTSTRAP", "k:9092")
    assert isinstance(bus_from_env(), KafkaBus)
    assert made[0]["acks"] == "all" and made[0]["enable.idempotence"] and made[0]["delivery.timeout.ms"] == 10_000


def test_a_message_that_is_too_large_is_not_worth_another_try():
    too_large = FakeError(confluent_kafka.KafkaError.MSG_SIZE_TOO_LARGE, "too large")
    with pytest.raises(ValueError, match="too large"):
        KafkaBus("k:9092", producer=FakeProducer([too_large])).publish("notam.raw.v1", "A1/26", LOAD)


def test_a_message_the_client_itself_refuses_is_treated_like_the_brokers_answer():
    """librdkafka checks the size inside produce(), so it raises there and never calls back."""

    class Refuses(FakeProducer):
        def produce(self, *args, **kwargs):
            raise confluent_kafka.KafkaException(self.errors[0])

    def bus(code):
        return KafkaBus("k:9092", producer=Refuses([confluent_kafka.KafkaError(code)]))

    with pytest.raises(ValueError, match="notam.raw.v1: .*MSG_SIZE_TOO_LARGE"):
        bus(confluent_kafka.KafkaError.MSG_SIZE_TOO_LARGE).send("notam.raw.v1", b"1")
    with pytest.raises(DeliveryError):
        bus(confluent_kafka.KafkaError._QUEUE_FULL).send("notam.raw.v1", b"1")


def test_the_real_client_refuses_a_message_that_is_too_large():
    bus = KafkaBus("127.0.0.1:9", timeout_s=0.1)
    with pytest.raises(ValueError, match="MSG_SIZE_TOO_LARGE"):
        bus.send("notam.raw.v1.dlq", b"x" * 2_000_000)


def test_the_input_is_not_committed_while_its_result_is_not_delivered(monkeypatch):
    out = KafkaBus("k:9092", producer=FakeProducer([FakeError(confluent_kafka.KafkaError._MSG_TIMED_OUT)]))
    commits_seen = []

    def handle(topic, event):
        commits_seen.append(list(FakeConsumer.last.commits))
        out.publish("notam.raw.v1", "A1/26", event)

    consumer = run(monkeypatch, [json.dumps(LOAD).encode()], handle)
    assert commits_seen == [[], []], "handled twice, the second time still without a commit"
    assert consumer.commits == [0] and len(out.producer.sent) == 1


def test_a_poison_message_is_dead_lettered_and_the_next_one_is_handled(monkeypatch):
    dlq = KafkaBus("k:9092", producer=FakeProducer())
    metrics, handled = Metrics("svc"), []
    consumer = run(
        monkeypatch,
        [b"\xff", None, json.dumps(LOAD).encode()],
        lambda topic, event: handled.append(event["event_id"]),
        dlq=dlq,
        metrics=metrics,
    )
    assert handled == ["e-1"] and consumer.commits == [0, 1, 2]
    assert [(t, v["topic"]) for t, _, v in dlq.producer.sent] == [("notam.raw.v1.dlq", "notam.raw.v1")] * 2
    labels = {"service": "svc", "topic": "notam.raw.v1", "outcome": "dlq"}
    assert metrics.registry.get_sample_value("crewops_events_total", labels) == 2


def test_a_dead_letter_that_is_not_delivered_keeps_the_input(monkeypatch):
    dlq = KafkaBus("k:9092", producer=FakeProducer([FakeError(confluent_kafka.KafkaError._MSG_TIMED_OUT)]))
    consumer = run(monkeypatch, [b"\xff"], lambda t, e: None, dlq=dlq)
    assert len(dlq.producer.sent) == 1 and consumer.commits == [0]


def test_a_dead_letter_the_broker_will_never_take_is_logged_and_passed(monkeypatch, caplog):
    dlq = KafkaBus("k:9092", producer=FakeProducer([FakeError(confluent_kafka.KafkaError.MSG_SIZE_TOO_LARGE, "big")]))
    consumer = run(monkeypatch, [b"\xff"], lambda t, e: None, dlq=dlq)
    assert consumer.commits == [0] and "offset 0" in caplog.text


def test_a_dependency_that_is_down_is_waited_for_and_state_feeds_never_commit(monkeypatch):
    tries = []

    def handle(topic, event):
        tries.append(1)
        if len(tries) == 1:
            raise ConnectionError("store away")

    consumer = run(monkeypatch, [json.dumps(LOAD).encode()], handle, retry_on=(ConnectionError,), commit=False)
    assert len(tries) == 2 and consumer.commits == []


def test_a_replicas_own_feed_logs_what_it_cannot_read_and_writes_no_dead_letter(monkeypatch, caplog):
    """It is read from the start at every start of every replica: a dead letter each time would be the same one."""
    dlq, metrics = KafkaBus("k:9092", producer=FakeProducer()), Metrics("svc")
    handled = []
    values = [b"\xff", json.dumps(LOAD).encode()]
    run(monkeypatch, values, lambda t, e: handled.append(t), dlq=dlq, metrics=metrics, commit=False)
    assert dlq.producer.sent == [] and len(handled) == 1
    assert "notam.raw.v1 offset 0" in caplog.text
    count = metrics.registry.get_sample_value
    labels = {"service": "svc", "topic": "notam.raw.v1"}
    assert count("crewops_events_total", labels | {"outcome": "unreadable"}) == 1
    assert not count("crewops_events_total", labels | {"outcome": "dlq"})


def test_what_the_broker_refuses_is_logged_once_a_minute_and_counted(monkeypatch, caplog):
    """A missing right comes back from poll() as an error, again and again; the pod stays ready meanwhile."""
    now, metrics, handled = [0.0], Metrics("svc"), []

    def later():
        now[0] += 25
        return now[0]

    monkeypatch.setattr(bus_module, "time", SimpleNamespace(monotonic=later))
    denied = FakeError(confluent_kafka.KafkaError.TOPIC_AUTHORIZATION_FAILED, "Topic authorization failed")
    no_group = FakeError(confluent_kafka.KafkaError.GROUP_AUTHORIZATION_FAILED, "Group authorization failed")
    values = [Message(None, None, error=denied) for _ in range(4)]
    values += [Message(None, None, topic=None, error=no_group), json.dumps(LOAD).encode()]
    consumer = run(monkeypatch, values, lambda t, e: handled.append(t), polls=8, metrics=metrics)
    assert caplog.text.count("Topic authorization failed") == 2, "at 25 s and at 100 s"
    assert caplog.text.count("Group authorization failed") == 1
    count = metrics.registry.get_sample_value
    refused = {"service": "svc", "outcome": "read_error"}
    assert count("crewops_events_total", refused | {"topic": "notam.raw.v1"}) == 4
    assert count("crewops_events_total", refused | {"topic": "g"}) == 1, "no topic: counted under the group"
    assert handled == ["notam.raw.v1"] and consumer.commits == [5]
    assert run(monkeypatch, values[:1], print).commits == [], "without metrics it is only logged"


def test_the_services_consumers_get_a_dead_letter_producer(monkeypatch):
    monkeypatch.setattr(confluent_kafka, "Producer", lambda config: FakeProducer())
    monkeypatch.setattr(confluent_kafka, "Consumer", FakeConsumer)
    monkeypatch.setattr(FakeConsumer, "values", [b"\xff"])
    metrics = Metrics("svc")
    env = {"KAFKA_BOOTSTRAP": "k:9092"}
    [runner] = cs.kafka_consumers("svc", [("raw", "g", ["notam.raw.v1"], lambda t, e: None, {})], metrics, env)
    left = iter(range(3))
    runner.consume("k:9092", "g", ["notam.raw.v1"], runner.handle, stop=lambda: next(left, None) is None)
    labels = {"service": "svc", "topic": "notam.raw.v1", "outcome": "dlq"}
    assert metrics.registry.get_sample_value("crewops_events_total", labels) == 1


def test_a_debounced_run_whose_result_was_not_delivered_runs_again():
    now, runs = {"t": 0.0}, []

    def action(key, value):
        runs.append(value)
        if len(runs) == 1:
            raise DeliveryError("broker away")

    deb = cs.Debouncer("work", action, quiet_s=5, clock=lambda: now["t"])
    deb.offer("a", 1)
    deb.flush(force=True)
    assert deb.pending == 1 and deb.failures == 1
    now["t"] = 6
    deb.flush()
    assert runs == [1, 1] and deb.pending == 0


def test_a_debouncer_that_stops_first_runs_what_is_waiting():
    runs = []
    deb = cs.Debouncer("work", lambda k, v: runs.append(v), quiet_s=60)
    deb.start()
    deb.offer("a", 1)  # its message is already committed
    deb.stop()
    assert runs == [1] and deb.pending == 0
