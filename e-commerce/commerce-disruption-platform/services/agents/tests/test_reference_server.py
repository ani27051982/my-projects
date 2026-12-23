# Author: Animesh Kumar Dubey
"""The stand-in provider is used through the real OpenAI client, as the agents use it."""

import time

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from openai import OpenAI

import app.reference_server as reference_server
from app.graph import analyze_disruption, create_graph
from app.providers import AIProviderError, OpenAIChatModel, OpenAIEmbedder
from tests.test_graph import FakeRetriever, sample_request


@pytest.fixture
def server():
    return TestClient(reference_server.create_app(dimension=32))


def client(server):
    return OpenAI(api_key="any", base_url="http://testserver/v1", http_client=server, max_retries=0)


def test_a_whole_investigation_runs_on_it(server):
    tokens = []
    model = OpenAIChatModel(client(server), "agent-primary", on_usage=tokens.append)
    graph = create_graph(InMemorySaver(), {"model": model, "retriever": FakeRetriever()})
    result = analyze_disruption(graph, sample_request(), "run-1")
    assert result.status == "recommendations_ready"
    assert server.get("/calls").json() == {"agent-primary": result.model_calls}
    assert len(tokens) == result.model_calls and min(tokens) > 100
    assert server.get("/health/live").json() == {"status": "ok"}


def test_embeddings_have_the_configured_size(server):
    vector = OpenAIEmbedder(client(server), "agent-embeddings").embed("refund policy")
    assert len(vector) == 32
    many = client(server).embeddings.create(model="m", input=["a", "b"])
    assert [item.index for item in many.data] == [0, 1]


def test_one_model_can_be_told_to_fail_or_to_be_slow(server):
    assert server.post("/control/agent-primary", json={"status": 503}).status_code == 200
    failing = OpenAIEmbedder(client(server), "agent-primary")
    with pytest.raises(AIProviderError):
        failing.embed("x")
    assert OpenAIEmbedder(client(server), "agent-backup").embed("x")
    server.post("/control/agent-primary", json={"delay_seconds": 0.2})
    started = time.monotonic()
    failing.embed("x")
    assert time.monotonic() - started >= 0.2
    server.post("/control/agent-primary", json={})
    assert failing.embed("x")


def test_other_questions_are_refused(server):
    messages = [{"role": "system", "content": "Be nice"}, {"role": "user", "content": "Hello"}]
    answer = server.post("/v1/chat/completions", json={"model": "m", "messages": messages})
    assert answer.status_code == 400


def test_it_starts_with_its_settings(monkeypatch):
    started = {}
    monkeypatch.setenv("REFERENCE_DELAY_SECONDS", "0")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "16")
    monkeypatch.setenv("PORT", "8123")
    monkeypatch.setattr(
        reference_server.uvicorn, "run", lambda app, **options: started.update(options, app=app)
    )
    reference_server.main()
    assert started["port"] == 8123
    answer = TestClient(started["app"]).post("/v1/embeddings", json={"model": "m", "input": "x"})
    assert len(answer.json()["data"][0]["embedding"]) == 16
