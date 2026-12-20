# Author: Animesh Kumar Dubey
"""HTTP boundary tests for health and internal service authentication."""

from fastapi.testclient import TestClient

from app.domain import DisruptionAnalysis
from app.main import app
from app.providers import AIProviderError


def disruption_payload():
    return {
        "tenant_id": "tenant-a",
        "event_id": "event-1",
        "disruption_type": "supplier_delay",
        "summary": "Supplier shipment is delayed.",
        "affected_skus": ["SKU-1"],
        "region": "west",
        "signals": [
            {
                "source": "supplier",
                "entity_id": "supplier-1",
                "description": "Estimated arrival delayed.",
                "observed_at": "2026-12-19T10:00:00Z",
                "attributes": {"delay_hours": 24},
            }
        ],
    }


def test_liveness_is_public_and_minimal():
    response = TestClient(app).get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_fails_before_dependencies_initialize():
    response = TestClient(app).get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "SERVICE_NOT_READY"


def test_analysis_rejects_missing_service_token():
    response = TestClient(app).post(
        "/internal/v1/disruptions/analyze",
        json={},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "SERVICE_AUTH_FAILED"


def test_risk_api_requires_service_token_and_returns_explainable_prediction(monkeypatch):
    payload = {
        "inventory_coverage_hours": 12,
        "supplier_delay_hours": 24,
        "carrier_delay_hours": 2,
        "warehouse_backlog_orders": 50,
        "daily_demand_units": 100,
    }
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    client = TestClient(app)
    assert client.post("/internal/v1/risk/score", json=payload).status_code == 401
    response = client.post(
        "/internal/v1/risk/score",
        headers={"X-Service-Token": "unit-token"},
        json=payload,
    )
    assert response.status_code == 200
    assert response.json()["risk_band"] in {"low", "medium", "high"}


def test_ready_when_graph_and_retriever_are_initialized():
    app.state.graph = object()
    app.state.retriever = object()
    try:
        assert TestClient(app).get("/health/ready").json() == {"status": "ready"}
    finally:
        del app.state.graph
        del app.state.retriever


def test_analysis_returns_graph_result(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    app.state.graph = object()
    app.state.provider = object()
    app.state.retriever = object()
    monkeypatch.setattr(
        "app.main.analyze_disruption",
        lambda graph, body, run_id: DisruptionAnalysis(
            event_id=body.event_id,
            workflow_run_id=run_id,
            status="insufficient_evidence",
            risk_band="unknown",
            findings=[],
            evidence=[],
            recommendations=[],
            approval_required=True,
        ),
    )
    response = TestClient(app).post(
        "/internal/v1/disruptions/analyze",
        headers={"X-Service-Token": "unit-token"},
        json=disruption_payload(),
    )
    assert response.status_code == 200
    assert response.json()["event_id"] == "event-1"
    for field in ("graph", "provider", "retriever"):
        delattr(app.state, field)


def test_analysis_maps_provider_errors_to_retryable_response(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    app.state.graph = object()
    app.state.provider = object()
    app.state.retriever = object()
    monkeypatch.setattr(
        "app.main.analyze_disruption",
        lambda *args: (_ for _ in ()).throw(AIProviderError("provider down")),
    )
    response = TestClient(app).post(
        "/internal/v1/disruptions/analyze",
        headers={"X-Service-Token": "unit-token"},
        json=disruption_payload(),
    )
    assert response.status_code == 503
    assert response.json()["detail"]["retryable"] is True
    for field in ("graph", "provider", "retriever"):
        delattr(app.state, field)


def test_analysis_hides_unexpected_exception_details(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    app.state.graph = object()
    app.state.provider = object()
    app.state.retriever = object()
    monkeypatch.setattr(
        "app.main.analyze_disruption",
        lambda *args: (_ for _ in ()).throw(RuntimeError("sensitive internal detail")),
    )
    response = TestClient(app).post(
        "/internal/v1/disruptions/analyze",
        headers={"X-Service-Token": "unit-token"},
        json=disruption_payload(),
    )
    assert response.status_code == 500
    assert "sensitive internal detail" not in response.text
    for field in ("graph", "provider", "retriever"):
        delattr(app.state, field)


def test_knowledge_ingestion_success_and_validation_error(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")

    class Retriever:
        def ingest(self, *args):
            if args[-1] == "bad":
                raise ValueError("invalid chunk")
            return "chunk-abc"

    app.state.retriever = Retriever()
    payload = {
        "tenant_id": "tenant-a",
        "source_id": "policy-1",
        "title": "Policy",
        "category": "refund_policy",
        "text": "Allowed policy text",
    }
    client = TestClient(app)
    headers = {"X-Service-Token": "unit-token"}
    assert (
        client.post("/internal/v1/knowledge/documents", headers=headers, json=payload).status_code
        == 201
    )
    payload["text"] = "bad"
    response = client.post("/internal/v1/knowledge/documents", headers=headers, json=payload)
    assert response.status_code == 422
    del app.state.retriever


def test_knowledge_ingestion_maps_provider_failure(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")

    class Retriever:
        def ingest(self, *args):
            raise AIProviderError("internal embedding issue")

    app.state.retriever = Retriever()
    response = TestClient(app).post(
        "/internal/v1/knowledge/documents",
        headers={"X-Service-Token": "unit-token"},
        json={
            "tenant_id": "tenant-a",
            "source_id": "policy-1",
            "title": "Policy",
            "category": "refund_policy",
            "text": "Allowed policy text",
        },
    )
    assert response.status_code == 503
    del app.state.retriever
