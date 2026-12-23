# Author: Animesh Kumar Dubey
"""The worker and the knowledge upgrade against a real Kafka, PostgreSQL and Qdrant.

These tests need Docker. The model provider is the scripted reference server.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
import uvicorn
from confluent_kafka import Consumer
from confluent_kafka.admin import AdminClient, NewTopic
from qdrant_client import QdrantClient, models
from testcontainers.community.kafka import RedpandaContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

import app.investigation_worker as worker
import app.knowledge_upgrade as knowledge_upgrade
from app import kafka
from app.providers import build_embedder
from app.reference_server import create_app
from app.retrieval import KnowledgeRetriever
from app.seed import seed_sample_knowledge
from tests.test_graph import sample_request

MIGRATIONS = Path(__file__).parents[2] / "api-java/src/main/resources/db/migration"


@pytest.fixture(scope="module")
def reference_model():
    """The scripted provider on a free port, slow enough to be interrupted in the middle."""
    server = uvicorn.Server(
        uvicorn.Config(create_app(0.4, 1536), host="127.0.0.1", port=0, log_level="warning")
    )
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    thread.join(10)


@pytest.fixture(scope="module")
def database_url():
    container = (
        DockerContainer("postgres:16-alpine")
        .with_env("POSTGRES_PASSWORD", "test")
        .with_exposed_ports(5432)
        .waiting_for(LogMessageWaitStrategy("ready to accept connections", times=2))
    )
    with container:
        host, port = container.get_container_host_ip(), container.get_exposed_port(5432)
        yield f"postgresql://postgres:test@{host}:{port}/postgres"


@contextmanager
def removed_afterwards(container):
    """Removes a container however far its start got."""
    try:
        yield
    finally:
        container.stop()


@pytest.fixture(scope="module")
def platform(database_url, reference_model):
    """The settings of a worker whose neighbours all run for real."""
    qdrant = (
        DockerContainer("qdrant/qdrant:v1.20.4")
        .with_exposed_ports(6333)
        .waiting_for(LogMessageWaitStrategy("Qdrant HTTP listening"))
    )
    broker = RedpandaContainer("redpandadata/redpanda:v24.3.8")
    with removed_afterwards(broker), qdrant:
        broker.start(timeout=90)
        address = broker.get_bootstrap_server()
        topics = [
            NewTopic(name, 1, 1)
            for name in (worker.REQUESTS, worker.PROGRESS, worker.RESULTS, worker.DEAD_LETTERS)
        ]
        admin = AdminClient({"bootstrap.servers": address})
        for created in admin.create_topics(topics).values():
            created.result(30)
        yield {
            "KAFKA_BOOTSTRAP_SERVERS": address,
            "DATABASE_URL": database_url,
            "QDRANT_URL": f"http://{qdrant.get_container_host_ip()}:{qdrant.get_exposed_port(6333)}",
            "LLM_BASE_URL": f"{reference_model}/v1",
            "EMBEDDING_BASE_URL": f"{reference_model}/v1",
            "REDIS_URL": "redis://127.0.0.1:1/0",  # Without Redis the token budget steps aside.
        }


@pytest.fixture
def settings(platform, monkeypatch):
    for name, value in platform.items():
        monkeypatch.setenv(name, value)
    return platform


class Listener:
    """Reads the topics the Java API reads."""

    def __init__(self, *topics):
        self.consumer = Consumer(
            kafka.client_config()
            | {"group.id": f"test-{time.time_ns()}", "auto.offset.reset": "earliest"}
        )
        self.consumer.subscribe(list(topics))

    def next(self, topic, investigation_id=None, seconds=90):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            message = self.consumer.poll(0.5)
            if message is None or message.error() or message.topic() != topic:
                continue
            body = message.value()
            if investigation_id is None:
                return body
            if json.loads(body)["investigationId"] == investigation_id:
                return json.loads(body)
        raise AssertionError(f"Nothing arrived on {topic}")


def options(result):
    return [
        (item["action_type"], item["simulation"], sorted(item["cited_chunk_ids"]))
        for item in result["analysis"]["recommendations"]
    ]


def ask(investigation_id, minutes=5):
    message = worker.InvestigationRequest(
        investigation_id=investigation_id,
        tenant_id="tenant-a",
        deadline=datetime.now(UTC) + timedelta(minutes=minutes),
        request=sample_request(),
    )
    kafka.send_and_wait(kafka.producer(), worker.REQUESTS, message.encoded(), b"case-1")


def test_a_killed_worker_is_replaced_by_one_that_continues_its_work(settings, reference_model):
    seed_sample_knowledge(KnowledgeRetriever.from_environment(build_embedder()), "tenant-a")
    listener = Listener(worker.PROGRESS, worker.RESULTS, worker.DEAD_LETTERS)

    def model_calls():
        return httpx.get(f"{reference_model}/calls").json().get("gpt-4o-mini", 0)

    async def serve_until(done):
        """Run the worker in this process until ``done`` returns, then stop it like Kubernetes."""
        serving = asyncio.create_task(worker.serve())
        try:
            return await asyncio.to_thread(done)
        finally:
            os.kill(os.getpid(), signal.SIGTERM)
            await serving

    # One undisturbed run shows how many model calls the case needs. A message that nobody can
    # read comes first and must not hold it up.
    kafka.send_and_wait(kafka.producer(), worker.REQUESTS, b"not json", b"case-0")
    ask("inv-quiet")
    quiet = asyncio.run(serve_until(lambda: listener.next(worker.RESULTS, "inv-quiet")))
    needed = model_calls()
    assert quiet["status"] == "DONE" and quiet["modelCalls"] == needed

    # The same case again, and this time the worker is killed in the middle.
    ask("inv-killed")
    first = subprocess.Popen([sys.executable, "-m", "app.investigation_worker"])
    try:
        for _ in range(4):
            step = listener.next(worker.PROGRESS, "inv-killed")
        before = model_calls() - needed
    finally:
        first.kill()
        first.wait()
    assert 0 < before < needed
    assert step["seq"] >= 4

    result = asyncio.run(serve_until(lambda: listener.next(worker.RESULTS, "inv-killed")))
    assert result["status"] == "DONE"
    # The specialists answer at the same time, so only the order of their citations may differ.
    assert options(result) == options(quiet)
    # Only the steps that were cut off are paid for twice; all four specialists can be among them.
    assert model_calls() - needed <= needed + 4
    assert result["modelCalls"] == needed

    dead = Listener(worker.DEAD_LETTERS)
    assert dead.next(worker.DEAD_LETTERS) == b"not json"


def test_only_one_worker_holds_the_lock_of_an_investigation(database_url):
    async def both():
        order = []

        async def work(name, seconds):
            async with worker.postgres_lock(database_url, "inv-1"):
                order.append(f"{name} in")
                await asyncio.sleep(seconds)
                order.append(f"{name} out")

        first = asyncio.create_task(work("first", 0.5))
        while not order:
            await asyncio.sleep(0.01)
        async with worker.postgres_lock(database_url, "inv-2"):
            order.append("another investigation")
        await asyncio.gather(first, work("second", 0))
        return order

    assert asyncio.run(both()) == [
        "first in", "another investigation", "first out", "second in", "second out",
    ]  # fmt: skip


def test_the_worker_does_not_start_without_a_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(worker.telemetry, "configure_telemetry", lambda name: None)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        worker.main()


def test_documents_from_before_the_upgrade_get_their_versions(
    settings, database_url, capsys, monkeypatch
):
    """The real migrations run over data of version 0.1, then the upgrade command follows."""
    scripts = sorted(MIGRATIONS.glob("V*.sql"), key=lambda path: int(path.name[1:].split("__")[0]))
    uploads = [
        ("policy", "old text", 1),
        ("policy", "new text", 2),
        ("playbook", "text A", 1),
        ("playbook", "text B", 2),
        ("playbook", "text A", 3),  # The first text came back.
    ]
    index = QdrantClient(url=settings["QDRANT_URL"])
    index.create_collection(
        "upgrade_test", models.VectorParams(size=2, distance=models.Distance.COSINE)
    )
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute("CREATE SCHEMA commerce")
        connection.execute("SET search_path TO commerce")
        for script in scripts[:6]:
            connection.execute(script.read_text())
        for number, (source, text, day) in enumerate(uploads):
            connection.execute(
                "INSERT INTO knowledge_document VALUES (%s, 'tenant-a', %s, 'Title', 'policy', %s,"
                " 'editor', make_timestamptz(2026, 1, %s, 0, 0, 0))",
                (f"doc-{number}", source, text, day),
            )
            index.upsert(
                "upgrade_test",
                [
                    models.PointStruct(
                        id=sorted({text for _, text, _ in uploads}).index(text),
                        vector=[1.0, 0.5],
                        payload={"tenant_id": "tenant-a", "source_id": source, "chunk_id": text},
                    )
                ],
                wait=True,
            )
        for script in scripts[6:]:
            connection.execute(script.read_text())

    monkeypatch.setenv("QDRANT_COLLECTION", "upgrade_test")
    for _ in range(2):  # A second run changes nothing.
        assert knowledge_upgrade.main() == 0
        assert "2 documents in use, 3 replaced texts" in capsys.readouterr().out
        points = index.scroll("upgrade_test")[0]
        assert {
            (p.payload["chunk_id"], p.payload["version"], p.payload["active"]) for p in points
        } == {("old text", 1, False), ("new text", 2, True), ("text B", 2, False),
              ("text A", 3, True)}  # fmt: skip
