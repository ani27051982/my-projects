# Author: Animesh Kumar Dubey
"""The HTTP contract of docs/api-contracts.md, section "AI risk service"."""

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from ai_risk import app as app_module
from ai_risk.app import create_app
from ai_risk.config import Settings
from tests.conftest import ALL_SIGNALS, session

pytestmark = pytest.mark.integration


@pytest.fixture
async def client():
    app = create_app(Settings())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http,
    ):
        yield http


async def test_health_and_metrics(client):
    assert (await client.get("/health/live")).json() == {"status": "UP"}
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "UP", "worker": "disabled", "model": "additive"}
    metrics = await client.get("/metrics")
    assert metrics.headers["content-type"].startswith("text/plain")
    for name in ("signals_total", "scoring_seconds", "worker_running", "dlq_messages_total"):
        assert f"ai_risk_{name}" in metrics.text


async def test_model_information(client):
    body = (await client.get("/v1/model")).json()
    assert set(body) == {"version", "kind", "threshold", "features", "evaluation"}
    assert body["kind"] == "additive"
    assert body["evaluation"]["data"] == "synthetic"


async def test_signal_contract(client):
    response = await client.post(
        "/v1/signals",
        json={
            "attempt_id": "attempt-42",
            "active_signals": ALL_SIGNALS,
            "session": session(multiple_faces_seconds=300, low_light_seconds=200),
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "signal_id",
        "attempt_id",
        "model_version",
        "model_kind",
        "score",
        "threshold",
        "requires_human_review",
        "reasons",
        "data_quality",
        "observed_seconds",
    }
    assert body["attempt_id"] == "attempt-42"
    assert body["requires_human_review"] is True
    assert set(body["reasons"][0]) == {"feature", "label", "value", "contribution"}
    assert [note["code"] for note in body["data_quality"]] == ["low_light"]
    text = (await client.get("/metrics")).text
    assert 'model_kind="additive",requires_human_review="true",source="http"' in text


@pytest.mark.parametrize(
    "change",
    [
        {"attempt_id": ""},
        {"active_signals": ["heartbeat"]},
        {"session": {}},
        {"session": session(voice_seconds=-1)},
    ],
)
async def test_invalid_signals_are_refused(client, change):
    body = {"attempt_id": "a", "active_signals": ["browser"], "session": session(), **change}
    assert (await client.post("/v1/signals", json=body)).status_code == 422


async def test_policy_search_contract(client):
    query = {"tenant_id": "tenant-1", "q": "Who decides an appeal?", "limit": 2}
    body = (await client.get("/v1/policies/search", params=query)).json()
    assert len(body["passages"]) == 2
    assert set(body["passages"][0]) == {"document_id", "title", "section", "excerpt", "score"}
    nothing = {**query, "q": "best pizza in town"}
    assert (await client.get("/v1/policies/search", params=nothing)).json() == {"passages": []}
    for wrong in ({"tenant_id": "*"}, {"tenant_id": ""}, {"q": ""}, {"limit": 21}):
        response = await client.get("/v1/policies/search", params={**query, **wrong})
        assert response.status_code == 422


@pytest.mark.regression
async def test_readiness_follows_the_worker(monkeypatch):
    class FakeWorker:
        def __init__(self, settings, model):
            self.running, self.stopped = False, False
            workers.append(self)

        async def run(self):
            try:
                await asyncio.Event().wait()
            finally:
                self.stopped = True

    workers = []
    monkeypatch.setattr(app_module, "SignalWorker", FakeWorker)
    monkeypatch.setenv("ENABLE_KAFKA_CONSUMER", "true")
    app = create_app()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        down = await client.get("/health/ready")
        assert (down.status_code, down.json()["status"]) == (503, "DOWN")
        assert (await client.get("/health/live")).status_code == 200
        workers[0].running = True
        assert (await client.get("/health/ready")).status_code == 200
    assert workers[0].stopped
