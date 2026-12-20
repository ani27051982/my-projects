# Author: Animesh Kumar Dubey
"""Startup wiring, run isolation and remaining error paths of the HTTP service."""

from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

import app.main as main
from app.domain import DisruptionAnalysis, DisruptionRequest
from app.graph import analyze_disruption, create_graph
from app.retrieval import KnowledgeRetriever
from tests.test_api import disruption_payload
from tests.test_graph import FakeRetriever, ScriptedModel, sample_request

HEADERS = {"X-Service-Token": "unit-token"}


class FakeSaver:
    def __init__(self):
        self.setup_called = False

    def setup(self):
        self.setup_called = True


def test_lifespan_requires_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"), TestClient(main.app):
        pass


def test_lifespan_wires_checkpointer_provider_retriever_and_graph(monkeypatch):
    saver = FakeSaver()
    opened = []

    @contextmanager
    def from_conn_string(url):
        opened.append(url)
        yield saver

    monkeypatch.setenv("DATABASE_URL", "postgresql://unit/db")
    monkeypatch.setattr(main.PostgresSaver, "from_conn_string", from_conn_string)
    monkeypatch.setattr(main, "build_language_model", lambda: "provider")
    monkeypatch.setattr(main, "build_embedder", lambda: "embedder")
    embedders = []
    monkeypatch.setattr(
        main.KnowledgeRetriever,
        "from_environment",
        classmethod(lambda cls, emb: embedders.append(emb) or "retriever"),
    )
    warmed = []
    monkeypatch.setattr(main.forecaster, "warm_up", lambda: warmed.append("forecaster"))
    monkeypatch.setattr(main.event_triage, "warm_up", lambda: warmed.append("triage"))
    monkeypatch.setenv("MAX_AGENT_CALLS", "12")
    monkeypatch.setattr(
        main,
        "create_graph",
        lambda checkpointer, services, limits: (checkpointer, services, limits),
    )
    with TestClient(main.app) as client:
        assert client.get("/health/ready").json() == {"status": "ready"}
        checkpointer, services, limits = main.app.state.graph
        assert checkpointer is saver
        assert services == {
            "model": "provider",
            "retriever": "retriever",
            "risk_model": main.risk_scorer,
            "forecaster": main.forecaster,
        }
        assert limits.max_model_calls == 12
        assert main.app.state.embedder == "embedder"
    assert embedders == ["embedder"]  # The retriever gets the embedder, not the chat model.
    assert warmed == ["forecaster", "triage"]
    assert opened == ["postgresql://unit/db"]
    assert saver.setup_called
    for field in ("graph", "provider", "retriever", "embedder"):
        delattr(main.app.state, field)


def test_each_investigation_gets_its_own_workflow_run(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    run_ids = []

    def fake_analyze(graph, body, run_id):
        run_ids.append(run_id)
        return DisruptionAnalysis(
            event_id=body.event_id,
            workflow_run_id=run_id,
            status="insufficient_evidence",
            risk_band="unknown",
            findings=[],
            evidence=[],
            recommendations=[],
        )

    main.app.state.graph = object()
    monkeypatch.setattr(main, "analyze_disruption", fake_analyze)
    client = TestClient(main.app)
    for _ in range(2):
        response = client.post(
            "/internal/v1/disruptions/analyze", headers=HEADERS, json=disruption_payload()
        )
        assert response.status_code == 200
    del main.app.state.graph
    assert len(set(run_ids)) == 2
    assert all(run_id.startswith("commerce-") for run_id in run_ids)


def test_repeat_investigation_does_not_duplicate_findings():
    graph = create_graph(InMemorySaver(), {"model": ScriptedModel(), "retriever": FakeRetriever()})
    first = analyze_disruption(graph, sample_request(), "run-a")
    second = analyze_disruption(graph, sample_request(), "run-b")
    assert len(first.findings) == len(second.findings) == 3
    assert len(second.evidence) == len(first.evidence)


def test_risk_validation_and_dependency_errors(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    client = TestClient(main.app)
    monkeypatch.setattr(
        main.risk_scorer, "predict", lambda features: (_ for _ in ()).throw(ValueError("range"))
    )
    response = client.post(
        "/internal/v1/risk/score",
        headers=HEADERS,
        json={
            "inventory_coverage_hours": 1,
            "supplier_delay_hours": 1,
            "carrier_delay_hours": 1,
            "warehouse_backlog_orders": 1,
            "daily_demand_units": 1,
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_RISK_FEATURES"

    main.app.state.graph = object()
    monkeypatch.setattr(
        main, "analyze_disruption", lambda *a: (_ for _ in ()).throw(TimeoutError("slow"))
    )
    response = client.post(
        "/internal/v1/disruptions/analyze", headers=HEADERS, json=disruption_payload()
    )
    del main.app.state.graph
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "DEPENDENCY_UNAVAILABLE"


def test_knowledge_store_outage_is_hidden(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")

    class BrokenRetriever:
        def ingest(self, *args):
            raise OSError("qdrant host 10.0.0.5 refused")

    main.app.state.retriever = BrokenRetriever()
    response = TestClient(main.app).post(
        "/internal/v1/knowledge/documents",
        headers=HEADERS,
        json={
            "tenant_id": "tenant-a",
            "source_id": "policy-1",
            "title": "Policy",
            "category": "refund_policy",
            "text": "Allowed policy text",
        },
    )
    del main.app.state.retriever
    assert response.status_code == 503
    assert "10.0.0.5" not in response.text


class FakeCollectionClient:
    def __init__(self, url, timeout, exists):
        self.url, self.timeout, self.exists = url, timeout, exists
        self.created = []
        self.indexes = []

    def collection_exists(self, name):
        return self.exists

    def create_collection(self, collection_name, vectors_config):
        self.created.append((collection_name, vectors_config.size))

    def create_payload_index(self, collection_name, field_name, field_schema):
        self.indexes.append(field_name)


@pytest.mark.parametrize("exists", [False, True])
def test_retriever_from_environment_creates_collection_once(monkeypatch, exists):
    clients = []

    def factory(url, timeout):
        clients.append(FakeCollectionClient(url, timeout, exists))
        return clients[-1]

    monkeypatch.setattr("app.retrieval.QdrantClient", factory)
    monkeypatch.setenv("QDRANT_URL", "http://qdrant.unit:6333")
    monkeypatch.setenv("QDRANT_COLLECTION", "unit_knowledge")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "3")
    retriever = KnowledgeRetriever.from_environment(object())
    client = clients[0]
    assert client.url == "http://qdrant.unit:6333"
    assert client.created == ([] if exists else [("unit_knowledge", 3)])
    assert client.indexes == ["tenant_id"]
    assert isinstance(retriever, KnowledgeRetriever)


def test_retrieve_rejects_query_vector_of_wrong_size():
    class OneDimension:
        def embed(self, text):
            return [0.5]

    retriever = KnowledgeRetriever(object(), OneDimension(), "knowledge", 3)
    with pytest.raises(ValueError, match="dimension"):
        retriever.retrieve("tenant-a", "query", ["refund_policy"])


def test_request_contract_rejects_null_signal_attributes():
    payload = disruption_payload()
    payload["signals"][0]["attributes"] = None
    with pytest.raises(ValueError):
        DisruptionRequest.model_validate(payload)


@pytest.mark.parametrize(
    ("flag", "tenant", "expected"),
    [("TRUE", "", ["demo-retail"]), ("true", "tenant-z", ["tenant-z"]), ("no", "x", [])],
)
def test_lifespan_seeds_sample_knowledge_only_when_enabled(monkeypatch, flag, tenant, expected):
    @contextmanager
    def from_conn_string(url):
        yield FakeSaver()

    seeded = []
    monkeypatch.setenv("DATABASE_URL", "postgresql://unit/db")
    monkeypatch.setenv("SEED_SAMPLE_KNOWLEDGE", flag)
    monkeypatch.setenv("SEED_TENANT", tenant)
    monkeypatch.setattr(main.PostgresSaver, "from_conn_string", from_conn_string)
    monkeypatch.setattr(main, "build_language_model", lambda: "provider")
    monkeypatch.setattr(main, "build_embedder", lambda: "embedder")
    monkeypatch.setattr(
        main.KnowledgeRetriever, "from_environment", classmethod(lambda cls, emb: "retriever")
    )
    monkeypatch.setattr(main.forecaster, "warm_up", lambda: None)
    monkeypatch.setattr(main, "create_graph", lambda *args: "graph")
    monkeypatch.setattr(
        main,
        "seed_sample_knowledge",
        lambda retriever, tenant_id: seeded.append((retriever, tenant_id)) or 9,
    )
    with TestClient(main.app):
        pass
    assert seeded == [("retriever", tenant_id) for tenant_id in expected]
    for field in ("graph", "provider", "retriever", "embedder"):
        delattr(main.app.state, field)
