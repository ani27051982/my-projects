# Author: Animesh Kumar Dubey
"""The background workers: route health and analytics, with a real Kafka and ClickHouse."""

import json
import logging
import signal
import threading
import time
import uuid

import httpx
import pytest
from confluent_kafka import Consumer as KafkaConsumer
from opentelemetry.exporter.otlp.proto.http import _log_exporter

from app import analytics, kafka, telemetry
from app import worker as worker_module
from app.analytics import AnalyticsConsumer
from app.clickhouse import ClickHouse
from app.health import RouteHealth
from app.online_features import FeatureServerClient
from app.resilience import Guard
from app.worker import DEAD_LETTERS, TOPIC, OutcomeWorker
from tests.fakes import FakeConsumer, FakeProducer, Msg
from tests.test_ml_platform import _feast_transport


def event(route="harbor-swift", success=False, **changes):
    return {
        "schemaVersion": 2,
        "eventId": str(uuid.uuid4()),
        "payoutId": str(uuid.uuid4()),
        "attemptNo": 1,
        "corridor": "INR-EUR",
        "routeId": route,
        "partner": "harbor-fx",
        "success": success,
        "status": "SETTLED" if success else "SOFT_FAILED",
        "latencyMs": 900,
        "isoReason": None if success else "TM01",
        "amount": 2500.0,
        "feeAmount": 10.5,
        "occurredAt": "2026-12-16T10:00:00.123456Z",
        **changes,
    }


class Feast:
    """A feature server that can be switched off."""

    def __init__(self):
        self.stored: dict = {}
        self.up = True
        answers = _feast_transport(self.stored)
        self.client = FeatureServerClient(
            "http://fs",
            httpx.Client(
                transport=httpx.MockTransport(
                    lambda r: answers.handle_request(r) if self.up else httpx.Response(503)
                )
            ),
            guard=Guard("fs", failures=1000, open_for=1, at_once=5),
        )


def drain(worker, consumer):
    worker.run(until=lambda: not consumer.messages)


def test_worker_counts_events_once_and_continues_from_saved_health():
    feast = Feast()
    feast.client.push(RouteHealth("harbor-swift", observations=30, success_ewma=0.8, cusum=1.0))
    failed = event()
    consumer = FakeConsumer(Msg(None, error="broker down"), Msg(failed), Msg(failed))
    worker = OutcomeWorker(consumer, feast.client, FakeProducer())
    drain(worker, consumer)
    assert consumer.topics == [TOPIC] and consumer.closed and consumer.commits == 2
    saved = feast.stored["harbor-swift"]
    assert saved["observations"] == 31, "30 from before the restart and one new, counted once"
    assert saved["success_ewma"] == pytest.approx(0.72)
    text = worker.metrics.registry
    assert text.get_sample_value("corridor_worker_events_total", {"result": "repeated"}) == 1


def test_a_refusal_about_the_beneficiary_does_not_count_against_the_partner():
    feast = Feast()
    consumer = FakeConsumer(Msg(event(status="HARD_FAILED", isoReason="AC04")), Msg(event()))
    worker = OutcomeWorker(consumer, feast.client, FakeProducer())
    drain(worker, consumer)
    assert feast.stored["harbor-swift"]["observations"] == 1 and consumer.commits == 2


def test_unreadable_events_go_to_the_dead_letters():
    feast, letters = Feast(), FakeProducer()
    consumer = FakeConsumer(
        Msg(b"not json"), Msg(b""), Msg(event(success="yes")), Msg({"eventId": "1"}), Msg(event())
    )
    worker = OutcomeWorker(consumer, feast.client, letters)
    drain(worker, consumer)
    assert [topic for topic, *_ in letters.sent] == [DEAD_LETTERS] * 4
    assert letters.sent[0][1] == b"not json" and "JSONDecodeError" in letters.sent[0][3]["error"]
    assert feast.stored["harbor-swift"]["observations"] == 1
    with pytest.raises(RuntimeError, match="did not accept"):
        worker.dead_letters = FakeProducer(stuck=True)
        worker.handle(Msg(b"x"))


def test_feature_server_outage_loses_nothing_and_confirms_nothing():
    feast = Feast()
    now = [0.0]
    consumer = FakeConsumer(Msg(event()))
    worker = OutcomeWorker(consumer, feast.client, FakeProducer(), clock=lambda: now[0])
    drain(worker, consumer)
    assert consumer.commits == 1
    feast.up = False
    for _ in range(3):
        worker.handle(Msg(event()))
        worker.uncommitted = True
        worker.push()
    assert consumer.commits == 1 and list(worker.unpushed) == ["harbor-swift"]
    feast.up = True
    worker.push()
    assert consumer.commits == 1, "it waits before it tries again"
    now[0] = 5.0
    worker.push()
    assert consumer.commits == 2 and feast.stored["harbor-swift"]["observations"] == 4


def test_old_failures_that_arrive_late_do_not_take_a_partner_down_again():
    """After a Kafka outage newer results can arrive before older ones."""
    feast = Feast()
    worker = OutcomeWorker(FakeConsumer(), feast.client, FakeProducer())
    now = event(success=True, occurredAt="2026-12-16T10:05:00Z")
    for _ in range(25):
        worker.handle(Msg({**now, "eventId": str(uuid.uuid4())}))
    late = [Msg(event(occurredAt="2026-12-16T10:03:59Z")) for _ in range(20)]
    assert {worker.handle(m) for m in late} == {"out of date"}
    assert worker.health.get("harbor-swift").state == "ok"
    # Results of the same minute arrive in any order all the time, and all of them count.
    assert worker.handle(Msg(event(occurredAt="2026-12-16T10:04:30Z"))) == "applied"
    worker.push()
    saved = feast.stored["harbor-swift"]
    assert saved["observations"] == 26
    # The time of the newest result is stored, so a restarted worker knows it too.
    again = OutcomeWorker(FakeConsumer(), feast.client, FakeProducer())
    assert again.handle(late[0]) == "out of date"


def test_a_rebalance_starts_from_the_saved_health_again():
    feast = Feast()
    worker = OutcomeWorker(FakeConsumer(), feast.client, FakeProducer())
    read_twice = Msg(event())
    worker.handle(read_twice)
    worker.assigned(None, [0, 1])  # before the push: Kafka will deliver the event again
    assert worker.handle(read_twice) == "applied"
    worker.push()
    assert feast.stored["harbor-swift"]["observations"] == 1


def test_worker_waits_for_history_and_can_be_stopped_meanwhile(monkeypatch):
    feast = Feast()
    feast.up = False
    worker = OutcomeWorker(FakeConsumer(), feast.client, FakeProducer(), retry_every=0.01)
    waiting = []

    def back():
        name = "corridor_worker_unpushed_routes"
        waiting.append(worker.metrics.registry.get_sample_value(name))
        feast.up = True

    threading.Timer(0.1, back).start()
    assert worker.handle(Msg(event())) == "applied"
    assert waiting == [1], "the alert RouteHealthNotShared watches this number"
    assert "harbor-swift" in worker.known_routes
    feast.up = False
    threading.Timer(0.1, worker.stop).start()
    worker.handle(Msg(event("atlas-swift")))
    assert "atlas-swift" not in worker.known_routes
    monkeypatch.setattr(worker_module, "REMEMBERED_EVENTS", 1)
    worker.handle(Msg(event()))
    assert len(worker.seen) == 2, "the oldest event id is forgotten"


def _topic(bootstrap, *messages, topic=TOPIC):
    producer = kafka.producer()
    for m in messages:
        producer.produce(topic, value=m if isinstance(m, bytes) else json.dumps(m).encode())
    assert producer.flush(20) == 0


def _run_until(target, stop, condition, seconds=40):
    """Run a worker's main() here, as signals need the main thread, and stop it from another."""

    def watch():
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not condition():
            time.sleep(0.1)
        stop()

    threading.Thread(target=watch, daemon=True).start()
    target()


def test_worker_main_with_a_real_broker(kafka_server, monkeypatch):
    feast = Feast()
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", kafka_server)
    monkeypatch.setenv("KAFKA_GROUP_ID", f"worker-{uuid.uuid4()}")
    monkeypatch.setenv("METRICS_PORT", "0")
    monkeypatch.setattr(worker_module, "FeatureServerClient", lambda url, timeout: feast.client)
    _topic(kafka_server, event("summit-sepa", True), b"broken", event("summit-sepa", True))
    _run_until(
        worker_module.main,
        lambda: signal.raise_signal(signal.SIGTERM),
        lambda: feast.stored.get("summit-sepa", {}).get("observations") == 2,
    )
    assert feast.stored["summit-sepa"]["success_ewma"] == 1.0
    letters = KafkaConsumer(kafka.consumer_config(kafka_server, f"check-{uuid.uuid4()}"))
    letters.subscribe([DEAD_LETTERS])
    found = None
    for _ in range(100):
        found = letters.poll(0.5)
        if found is not None and not found.error():
            break
    assert found.value() == b"broken"
    letters.close()


def payout_event(status="COMPLETED", **changes):
    return {
        "schemaVersion": 2,
        "eventId": str(uuid.uuid4()),
        "payoutId": str(uuid.uuid4()),
        "merchantId": "m",
        "corridor": "INR-EUR",
        "status": status,
        "failureReason": None,
        "amount": 100.25,
        "occurredAt": "2026-12-16T10:00:00Z",
        **changes,
    }


PAYOUTS = "corridor.payout-events"


def test_analytics_stores_each_event_once_and_sets_bad_ones_aside(clickhouse):
    good, again = event(), payout_event()
    bad = event(latencyMs="soon")
    consumer = FakeConsumer(
        Msg(None, error="broker down"),
        Msg(good),
        Msg(bad),
        Msg(b"{"),
        Msg(again, topic=PAYOUTS),
        Msg(again, topic=PAYOUTS),
    )
    letters = FakeProducer()
    worker = AnalyticsConsumer(consumer, clickhouse, letters, batch=5)
    drain(worker, consumer)
    assert consumer.commits == 1 and consumer.closed and worker.pending == []
    assert worker.rejected == 2 and {v for _, v, *_ in letters.sent} == {
        b"{",
        json.dumps(bad).encode(),
    }
    row = clickhouse.rows("SELECT * FROM attempts FINAL")[0]
    assert row["eventId"] == good["eventId"] and row["feeAmount"] == 10.5
    assert row["occurredAt"].startswith("2026-12-16 10:00:00.123")
    assert clickhouse.rows("SELECT count() AS n FROM payouts FINAL") == [{"n": 1}]


def test_analytics_waits_while_clickhouse_is_down():
    calls = []

    def handler(request):
        calls.append(request.url.params["query"][:6])
        return httpx.Response(500 if len(calls) < 3 else 200)

    store = ClickHouse("http://ch", client=httpx.Client(transport=httpx.MockTransport(handler)))
    consumer = FakeConsumer(Msg(event()))
    worker = AnalyticsConsumer(consumer, store, FakeProducer(), max_wait=0, retry_after=0.01)
    drain(worker, consumer)
    assert worker.stored == 1 and consumer.commits == 1 and calls[-1] == "INSERT"

    def down(request):
        raise httpx.ConnectError("refused")

    store.client = httpx.Client(transport=httpx.MockTransport(down))
    worker.pending = [Msg(event())]
    threading.Timer(0.05, worker.stop).start()
    worker.write()
    assert consumer.commits == 1 and worker.pending, "stopped before it was stored: not confirmed"


def test_analytics_main_with_real_kafka_and_clickhouse(
    kafka_server, clickhouse, clickhouse_url, monkeypatch
):
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", kafka_server)
    monkeypatch.setenv("KAFKA_GROUP_ID", f"analytics-{uuid.uuid4()}")
    monkeypatch.setenv("CLICKHOUSE_URL", clickhouse_url)
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-only")
    monkeypatch.setenv("CLICKHOUSE_DATABASE", "corridor_test")
    _topic(kafka_server, *[payout_event(corridor="INR-SGD") for _ in range(20)], topic=PAYOUTS)
    count = "SELECT count() AS n FROM payouts FINAL WHERE corridor = 'INR-SGD'"
    _run_until(
        analytics.main,
        lambda: signal.raise_signal(signal.SIGTERM),
        lambda: clickhouse.rows(count)[0]["n"] == 20,
    )
    assert clickhouse.rows(count) == [{"n": 20}]


def test_logs_are_exported_with_the_service_name(monkeypatch):
    sent = []

    class Exporter:
        def __init__(self, endpoint):
            self.endpoint = endpoint

        def export(self, batch):
            sent.extend((self.endpoint, r.resource.attributes, r.log_record.body) for r in batch)

        def shutdown(self):
            pass

        def force_flush(self, timeout_millis=0):
            return True

    assert telemetry.setup_logging("quiet", "http://otel:4318") is None
    monkeypatch.setenv("OTEL_LOGS_ENABLED", "true")
    monkeypatch.setattr(_log_exporter, "OTLPLogExporter", Exporter)
    root = logging.getLogger()
    before = list(root.handlers)
    provider = telemetry.setup_logging("loud", "http://otel:4318/")
    try:
        logging.getLogger("route-policy").warning("partner is down")
        provider.force_flush()
    finally:
        root.handlers = before
        provider.shutdown()
    endpoint, resource, body = sent[0]
    assert endpoint == "http://otel:4318/v1/logs" and body == "partner is down"
    assert resource["service.name"] == "loud"


@pytest.mark.parametrize("module", [worker_module, analytics])
def test_mains_send_their_last_log_lines_before_they_end(module, monkeypatch):
    closed = []

    class Logs:
        def shutdown(self):
            closed.append(True)

    class Worker:
        metrics = worker_module.WorkerMetrics()

        def __init__(self, *args):
            pass

        def run(self):
            pass

        def stop(self, *args):
            pass

    monkeypatch.setenv("METRICS_PORT", "0")
    monkeypatch.setattr(module, "setup_logging", lambda name: Logs())
    monkeypatch.setattr(module, "OutcomeWorker", Worker, raising=False)
    monkeypatch.setattr(module, "AnalyticsConsumer", Worker, raising=False)
    module.main()
    assert closed == [True]
