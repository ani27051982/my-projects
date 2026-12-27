# Author: Animesh Kumar Dubey
"""The investigation worker against a scripted Kafka: order, limits, failures and restarts."""

import asyncio
import base64
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from confluent_kafka import TopicPartition
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import NodeTimeoutError

import app.investigation_worker as worker
from app import kafka
from app.budget import TokenBudgetExceededError
from app.graph import create_graph
from app.providers import AIProviderError
from tests.test_graph import FakeRetriever, ScriptedModel, raising, sample_request

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


class Message:
    def __init__(self, value, offset=0, partition=0, error=None, headers=None):
        self._value = value if isinstance(value, bytes | None) else json.dumps(value).encode()
        self._offset, self._partition, self._error = offset, partition, error
        self._headers = headers

    def error(self):
        return self._error

    def value(self):
        return self._value

    def key(self):
        return b"case-1"

    def headers(self):
        return self._headers

    def topic(self):
        return worker.REQUESTS

    def partition(self):
        return self._partition

    def offset(self):
        return self._offset


class Consumer:
    def __init__(self, messages):
        self.messages = list(messages)
        self.committed, self.paused, self.closed = [], [], False

    def subscribe(self, topics, on_assign, on_revoke):
        self.on_assign, self.on_revoke = on_assign, on_revoke
        on_assign(self, self.assignment())

    def assignment(self):
        return [TopicPartition(worker.REQUESTS, 0)]

    def poll(self, timeout):
        if self.messages and not (self.paused and self.paused[-1]):
            return self.messages.pop(0)
        return None

    def commit(self, *, offsets, asynchronous):
        assert not asynchronous
        self.committed += [(item.partition, item.offset) for item in offsets]

    def pause(self, partitions):
        self.paused.append(True)

    def resume(self, partitions):
        self.paused.append(False)

    def close(self):
        self.closed = True


class Producer:
    """Kafka that may refuse the first messages of a topic."""

    def __init__(self, refuse=None):
        self.sent, self.refuse = [], refuse or {}
        self.waiting = 0

    def produce(self, topic, value, key, on_delivery):
        if self.refuse.get(topic, 0) > 0:
            self.refuse[topic] -= 1
            on_delivery("broker away", None)
            return
        self.sent.append((topic, json.loads(value) if value.startswith(b"{") else value, key))
        on_delivery(None, None)

    def flush(self, timeout):
        return self.waiting

    def on(self, topic):
        return [value for sent_to, value, _ in self.sent if sent_to == topic]


@asynccontextmanager
async def no_lock(_):
    yield


def job(investigation="inv-1", deadline=NOW + timedelta(minutes=10), **changes):
    return {
        "schemaVersion": 1,
        "investigationId": investigation,
        "tenantId": "tenant-a",
        "deadline": deadline.isoformat(),
        "request": sample_request().model_dump(),
    } | changes


def graph_of(model, saver=None):
    services = {"model": model, "retriever": FakeRetriever()}
    return create_graph(saver or InMemorySaver(), services)


def work(messages, model=None, producer=None, until=None, lock=no_lock, saver=None, at_once=2):
    """Run a worker until everything is confirmed, or until the test says so."""
    consumer, producer = Consumer(messages), producer or Producer()
    count = len(messages)
    subject = worker.InvestigationWorker(
        consumer,
        producer,
        graph_of(model or ScriptedModel(), saver),
        lock,
        at_once=at_once,
        now=lambda: NOW,
    )

    def finished():
        return not consumer.messages and consumer.committed and not subject.jobs

    async def main():
        running = asyncio.create_task(subject.run())
        async with asyncio.timeout(20):
            while not (until(consumer, producer) if until else finished()) and count:
                await asyncio.sleep(0.02)
        subject.stopping.set()
        await running

    asyncio.run(main())
    assert consumer.closed
    return consumer, producer


def test_a_request_becomes_progress_and_a_result():
    consumer, producer = work([Message(job(), headers=[("traceparent", b"00-1-2-01")])])
    (result,) = producer.on(worker.RESULTS)
    assert (result["schemaVersion"], result["investigationId"]) == (1, "inv-1")
    assert (result["status"], result["errorCode"], result["modelCalls"]) == ("DONE", None, 7)
    assert result["analysis"]["workflow_run_id"] == "inv-1"
    assert result["analysis"]["recommendations"][0]["simulation"]["synthetic"] is True

    steps = producer.on(worker.PROGRESS)
    assert [step["seq"] for step in steps] == list(range(1, len(steps) + 1))
    assert steps[0]["text"] == "An agent team took the case."
    board = result["analysis"]["conversation"]
    assert [step["text"] for step in steps[1:]] == [item["content"] for item in board]
    assert {step["agent"] for step in steps} >= {"system", "supervisor", "inventory"}
    assert consumer.committed == [(0, 1)]


def test_no_evidence_is_a_result_too():
    subject_model = ScriptedModel()
    consumer = Consumer([Message(job())])
    producer = Producer()
    services = {"model": subject_model, "retriever": FakeRetriever(return_evidence=False)}
    subject = worker.InvestigationWorker(
        consumer, producer, create_graph(InMemorySaver(), services), no_lock, now=lambda: NOW
    )
    result = asyncio.run(subject._investigate(worker.InvestigationRequest.model_validate(job())))
    assert result.status == "INSUFFICIENT"
    assert result.analysis["recommendations"] == []


@pytest.mark.parametrize(
    "body", [b"not json", None, b"[1]", {"investigationId": ""}, {"investigationId": "x" * 81}]
)
def test_unreadable_requests_go_to_the_dead_letters(body):
    consumer, producer = work([Message(body)])
    assert len(producer.on(worker.DEAD_LETTERS)) == 1
    assert producer.on(worker.RESULTS) == []
    assert consumer.committed == [(0, 1)]


def with_attribute(value):
    request = sample_request().model_dump()
    request["signals"][0]["attributes"] = {"x": value}
    return job(request=request)


@pytest.mark.parametrize(
    "body",
    [
        {"investigationId": "inv-1"},
        job(tenantId="tenant-b"),
        job(schemaVersion=2),
        with_attribute(None),
        with_attribute([1]),
    ],
)
def test_nobody_waits_for_a_request_that_can_never_run(body):
    consumer, producer = work([Message(body)])
    assert len(producer.on(worker.DEAD_LETTERS)) == 1
    (result,) = producer.on(worker.RESULTS)
    assert (result["investigationId"], result["schemaVersion"]) == ("inv-1", 1)
    assert (result["status"], result["errorCode"]) == ("FAILED", "INVALID_REQUEST")
    assert consumer.committed == [(0, 1)]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (AIProviderError("down"), "MODEL_UNAVAILABLE"),
        (TokenBudgetExceededError("used up"), "TOKEN_BUDGET_USED_UP"),
        (RuntimeError("secret detail"), "ANALYSIS_FAILED"),
    ],
)
def test_a_failed_run_says_why_without_details(error, code):
    _, producer = work([Message(job())], ScriptedModel(plan=raising(error)))
    (result,) = producer.on(worker.RESULTS)
    assert (result["status"], result["errorCode"], result["analysis"]) == ("FAILED", code, None)
    assert "secret" not in json.dumps(producer.on(worker.PROGRESS) + [result])


def test_time_limits_have_their_own_codes():
    timeout = NodeTimeoutError("synthesize", 60.0, kind="run", run_timeout=60.0)
    assert worker._error_code(timeout) == "STEP_TIMED_OUT"
    model = ScriptedModel()
    late = job(deadline=NOW - timedelta(seconds=1))
    _, producer = work([Message(late)], model)
    (result,) = producer.on(worker.RESULTS)
    assert result["errorCode"] == "TIMED_OUT"
    assert model.calls == []  # Nobody waits for it any more, so nothing is paid.


def test_a_result_waits_until_kafka_takes_it(monkeypatch):
    monkeypatch.setattr(worker, "SEND_AGAIN_SECONDS", 0.01)
    producer = Producer({worker.RESULTS: 3, worker.PROGRESS: 2})
    consumer, _ = work([Message(job())], producer=producer)
    assert len(producer.on(worker.RESULTS)) == 1
    assert producer.on(worker.PROGRESS)[0]["seq"] == 3  # Two lines were lost, the run was not.
    assert consumer.committed == [(0, 1)]


def test_only_so_many_run_at_once_and_others_wait_in_kafka():
    running, most = set(), []

    @asynccontextmanager
    async def watch(name):
        running.add(name)
        most.append(len(running))
        await asyncio.sleep(0.05)
        yield
        running.discard(name)

    messages = [Message(job(f"inv-{n}"), offset=n) for n in range(5)]
    consumer, producer = work(messages, lock=watch)
    assert max(most) == 2
    assert consumer.paused[:2] == [True, False]
    assert len(producer.on(worker.RESULTS)) == 5
    assert consumer.committed[-1] == (0, 5)


def test_a_stopped_worker_confirms_nothing_and_the_next_one_continues():
    saver = InMemorySaver()
    first = ScriptedModel()

    @asynccontextmanager
    async def never_ends(_):
        yield
        await asyncio.sleep(60)

    def synthesized(consumer, producer):
        return "synth" in first.calls

    consumer, producer = work(
        [Message(job())], first, until=synthesized, lock=never_ends, saver=saver
    )
    assert consumer.committed == [] and producer.on(worker.RESULTS) == []

    second = ScriptedModel()
    consumer, producer = work([Message(job())], second, saver=saver)
    assert set(second.calls) <= {"synth"}
    assert producer.on(worker.RESULTS)[0]["status"] == "DONE"
    assert consumer.committed == [(0, 1)]


def test_kafka_errors_are_logged_and_reading_goes_on(caplog):
    consumer, producer = work([Message(None, error="broker away"), Message(job())])
    assert "Kafka error: broker away" in caplog.text
    assert len(producer.on(worker.RESULTS)) == 1


def test_only_a_gapless_run_of_requests_is_confirmed():
    offsets = worker.Offsets()
    first, second, third = (Message(b"", offset=n) for n in (4, 5, 6))
    for message in (first, second, third):
        offsets.started(message)
    assert offsets.finished(second) is None
    assert offsets.finished(first) == 6
    offsets.forget([TopicPartition(worker.REQUESTS, 0)])
    assert offsets.finished(third) is None


def test_partitions_that_arrive_while_busy_start_paused():
    consumer = Consumer([])
    subject = worker.InvestigationWorker(consumer, Producer(), None, no_lock, at_once=0)
    subject._assigned(None, consumer.assignment())
    assert consumer.paused == [True]
    subject.offsets.started(Message(b"", offset=1))
    subject._revoked(None, consumer.assignment())
    assert subject.offsets.finished(Message(b"", offset=1)) is None


def test_the_backup_model_is_optional(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_BASE_URL", "http://ai-gateway:1975/v1")
    monkeypatch.setenv("LLM_MODEL", "agent-primary")
    monkeypatch.delenv("LLM_BACKUP_MODEL", raising=False)
    budget = type("Budget", (), {"spend": lambda self, tokens: spent.append(tokens)})()
    spent = []
    assert worker.build_model(budget).model_name == "agent-primary"
    monkeypatch.setenv("LLM_BACKUP_MODEL", "agent-backup")
    model = worker.build_model(budget)
    assert model.model_name == "agent-primary or agent-backup"
    model._routes[1].model._on_usage(12)
    assert spent == [12]


def test_kafka_settings_come_from_the_environment(monkeypatch):
    assert kafka.client_config({})["security.protocol"] == "PLAINTEXT"
    secure = {
        "KAFKA_BOOTSTRAP_SERVERS": "broker:9093",
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "agent",
        "KAFKA_SASL_PASSWORD": "unit",
    }
    config = kafka.client_config(secure)
    assert config["bootstrap.servers"] == "broker:9093"
    assert (config["sasl.mechanism"], config["sasl.username"]) == ("PLAIN", "agent")


def test_an_unsent_message_is_an_error():
    producer = Producer()
    producer.waiting = 1
    with pytest.raises(kafka.DeliveryError, match="no answer"):
        kafka.send_and_wait(producer, "t", b"{}", None)


def test_the_worker_needs_a_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        asyncio.run(worker.serve())


def test_managed_kafka_on_aws_gets_a_signed_token(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "unit")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "unit-only")
    config = kafka.client_config(
        {"KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "KAFKA_SASL_MECHANISM": "AWS_MSK_IAM"}
    )
    assert config["sasl.mechanism"] == "OAUTHBEARER" and "sasl.password" not in config
    token, ends = config["oauth_cb"]("")
    url = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
    assert url.startswith("https://kafka.eu-west-1.amazonaws.com/?Action=kafka-cluster%3AConnect")
    assert "X-Amz-Signature=" in url
    assert 0 < ends - time.time() <= 900


def test_managed_kafka_on_google_cloud_gets_the_account_token(monkeypatch):
    class Credentials:
        token, service_account_email = None, "agents@unit.iam.gserviceaccount.com"

        def refresh(self, _request):
            self.token, self.expiry = "secret-token", datetime(2027, 1, 1)

    monkeypatch.setattr("google.auth.default", lambda scopes: (Credentials(), "unit"))
    config = kafka.client_config(
        {"KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "KAFKA_SASL_MECHANISM": "GCP_IAM"}
    )
    token, ends = config["oauth_cb"]("")
    header, claims, secret = (
        base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)).decode()
        for part in token.split(".")
    )
    assert json.loads(header)["alg"] == "GOOG_OAUTH2_TOKEN"
    assert json.loads(claims)["sub"] == Credentials.service_account_email
    assert secret == "secret-token"
    assert ends == datetime(2027, 1, 1, tzinfo=UTC).timestamp()
