# Author: Animesh Kumar Dubey
"""HTTP boundary: health, scoring and the three steps of a knowledge document."""

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.providers import AIProviderError

DOCUMENT = {
    "tenant_id": "tenant-a",
    "source_id": "policy-1",
    "title": "Policy",
    "category": "refund_policy",
    "text": "Allowed policy text",
    "version": 3,
}
VERSION = {"tenant_id": "tenant-a", "source_id": "policy-1", "version": 3}
RISK = {
    "inventory_coverage_hours": 12,
    "supplier_delay_hours": 24,
    "carrier_delay_hours": 2,
    "warehouse_backlog_orders": 50,
    "daily_demand_units": 100,
}


class Retriever:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def _call(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if self.error:
            raise self.error
        return "chunk-abc"

    def ingest(self, *args, **kwargs):
        return self._call("ingest", *args, **kwargs)

    def activate(self, *args):
        return self._call("activate", *args)

    def remove(self, *args):
        return self._call("remove", *args)


@pytest.fixture
def client(signed_in):
    return TestClient(main.app, headers=signed_in)


@pytest.fixture
def with_retriever():
    def use(retriever):
        main.app.state.retriever = retriever
        return retriever

    yield use
    if hasattr(main.app.state, "retriever"):
        del main.app.state.retriever


def test_liveness_is_public_and_minimal():
    response = TestClient(main.app).get("/health/live")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_readiness_follows_the_startup(with_retriever):
    client = TestClient(main.app)
    response = client.get("/health/ready")
    assert (response.status_code, response.json()["detail"]["code"]) == (503, "SERVICE_NOT_READY")
    with_retriever(object())
    assert client.get("/health/ready").json() == {"status": "ready"}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/internal/v1/risk/score", RISK),
        ("/internal/v1/knowledge/documents", DOCUMENT),
        ("/internal/v1/knowledge/activate", VERSION),
        ("/internal/v1/knowledge/remove", VERSION),
        ("/internal/v1/events/assess", {}),
        ("/internal/v1/forecasts", {}),
        ("/internal/v1/simulations", {}),
    ],
)
def test_no_internal_call_works_without_a_service_token(path, body, issuer, monkeypatch):
    monkeypatch.setitem(main.app.dependency_overrides, main.service_auth, issuer.auth())
    response = TestClient(main.app).post(path, json=body)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "SERVICE_AUTH_FAILED"


def test_investigations_have_no_http_door(client):
    assert client.post("/internal/v1/disruptions/analyze", json={}).status_code == 404


def test_risk_score_is_explained(client):
    response = client.post("/internal/v1/risk/score", json=RISK)
    assert response.status_code == 200
    assert response.json()["risk_band"] in {"low", "medium", "high"}


def test_risk_features_out_of_range_are_a_client_error(client, monkeypatch):
    def refuse(_):
        raise ValueError("range")

    monkeypatch.setattr(main.risk_scorer, "predict", refuse)
    response = client.post("/internal/v1/risk/score", json=RISK)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_RISK_FEATURES"


def test_a_new_document_version_is_indexed_but_not_yet_searched(client, with_retriever):
    retriever = with_retriever(Retriever())
    response = client.post("/internal/v1/knowledge/documents", json=DOCUMENT)
    assert response.status_code == 201
    assert response.json() == {"status": "indexed", "chunk_id": "chunk-abc"}
    assert retriever.calls[0][2] == {"version": 3, "active": False}


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (ValueError("invalid chunk"), 422, "INVALID_KNOWLEDGE_DOCUMENT"),
        (AIProviderError("secret detail"), 503, "EMBEDDING_PROVIDER_UNAVAILABLE"),
        (OSError("qdrant host 10.0.0.5 refused"), 503, "KNOWLEDGE_INDEX_UNAVAILABLE"),
    ],
)
def test_indexing_failures_say_whether_to_try_again(client, with_retriever, error, status, code):
    with_retriever(Retriever(error))
    response = client.post("/internal/v1/knowledge/documents", json=DOCUMENT)
    assert (response.status_code, response.json()["detail"]["code"]) == (status, code)
    assert "secret" not in response.text and "10.0.0.5" not in response.text


def test_switching_and_removing_versions(client, with_retriever):
    retriever = with_retriever(Retriever())
    answer = client.post("/internal/v1/knowledge/activate", json=VERSION)
    assert answer.json() == {"status": "active"}
    answer = client.post("/internal/v1/knowledge/remove", json=VERSION)
    assert answer.json() == {"status": "removed"}
    assert [name for name, *_ in retriever.calls] == ["activate", "remove"]
    assert retriever.calls[0][1] == ("tenant-a", "policy-1", 3)


@pytest.mark.parametrize(
    ("step", "error", "status"),
    [
        ("activate", LookupError("not there"), 422),
        ("activate", OSError("down"), 503),
        ("remove", OSError("down"), 503),
    ],
)
def test_failures_of_a_switch(client, with_retriever, step, error, status):
    with_retriever(Retriever(error))
    assert client.post(f"/internal/v1/knowledge/{step}", json=VERSION).status_code == status
