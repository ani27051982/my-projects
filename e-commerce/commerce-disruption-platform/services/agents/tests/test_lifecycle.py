# Author: Animesh Kumar Dubey
"""Startup of the HTTP service, and runs that do not mix."""

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

import app.main as main
from app.graph import analyze_disruption, create_graph
from tests.test_graph import FakeRetriever, ScriptedModel, sample_request


@pytest.mark.parametrize(
    ("flag", "tenant", "expected"),
    [("TRUE", "", ["demo-retail"]), ("true", "tenant-z", ["tenant-z"]), ("no", "x", [])],
)
def test_startup_loads_everything_and_seeds_only_when_asked(
    monkeypatch, caplog, flag, tenant, expected
):
    seeded, warmed = [], []
    monkeypatch.setenv("SEED_SAMPLE_KNOWLEDGE", flag)
    monkeypatch.setenv("SEED_TENANT", tenant)
    monkeypatch.setattr(main, "build_embedder", lambda: "embedder")
    monkeypatch.setattr(main, "wait_until_ready", lambda embedder: tenant != "tenant-z")
    monkeypatch.setattr(
        main.KnowledgeRetriever, "from_environment", classmethod(lambda _, emb: f"uses {emb}")
    )
    monkeypatch.setattr(main.forecaster, "warm_up", lambda: warmed.append("forecaster"))
    monkeypatch.setattr(main.event_triage, "warm_up", lambda: warmed.append("triage"))
    monkeypatch.setattr(
        main,
        "seed_sample_knowledge",
        lambda retriever, tenant_id: seeded.append((retriever, tenant_id)) or 9,
    )
    with TestClient(main.app) as client:
        assert client.get("/health/ready").json() == {"status": "ready"}
    assert warmed == ["forecaster", "triage"]
    assert seeded == [("uses embedder", tenant_id) for tenant_id in expected]
    assert ("samples will be missing" in caplog.text) == (tenant == "tenant-z")
    assert TestClient(main.app).get("/health/ready").status_code == 503


def test_repeat_investigation_does_not_duplicate_findings():
    graph = create_graph(InMemorySaver(), {"model": ScriptedModel(), "retriever": FakeRetriever()})
    first = analyze_disruption(graph, sample_request(), "run-a")
    second = analyze_disruption(graph, sample_request(), "run-b")
    assert len(first.findings) == len(second.findings) == 3
    assert len(second.evidence) == len(first.evidence)
