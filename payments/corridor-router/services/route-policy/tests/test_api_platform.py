# Author: Animesh Kumar Dubey
"""API: ONNX backend, rollout and admin token, FX forecasts, metrics, tracing, settings."""

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import main as main_module
from app.config import Settings
from app.main import build_normaliser, create_app, load_forecaster, load_policy
from app.policy import NeuralLinearPolicy
from app.reasons import EmbeddingNormaliser
from app.telemetry import otlp_exporter
from tests.test_api import CANDIDATES, CONTEXT


def _settings(out, **kw):
    base = {
        "model_path": out / "policy.npz",
        "kill_switch": False,
        "reason_mode": "rules",
        "vllm_url": "http://vllm:8000",
        "vllm_model": "m",
        "fx_model_path": out / "fx_forecaster.joblib",
    }
    return Settings(**{**base, **kw})


def _route(client, rid="p-7"):
    return client.post(
        "/v1/route", json={"request_id": rid, "context": CONTEXT, "candidates": CANDIDATES}
    ).json()


def test_onnx_backend_and_fx(trained):
    _, _, out = trained
    client = TestClient(create_app(_settings(out, model_backend="onnx")))
    info = client.get("/v1/policy").json()
    assert info["backend"] == "onnx" and info["fx_forecaster"].startswith("fx-")
    assert info["health_source"] == "local" and info["rollout"]["mode"] == "off"
    body = _route(client)
    assert body["mode"] == "bandit" and set(body["fx_forecast"]) == {
        c["route_id"] for c in CANDIDATES
    }
    fx = client.post("/v1/fx/forecast", json={"context": CONTEXT, "candidates": CANDIDATES})
    assert fx.json()["forecasts"]["summit-sepa"]["p90_bps"] >= 0


def test_rollout_endpoints(trained, admin_auth):
    _, _, out = trained
    candidate = NeuralLinearPolicy.load(out / "policy.npz")
    candidate.version = "bandit-candidate"
    app = create_app(_settings(out, **admin_auth.settings), candidate=candidate)
    client = TestClient(app, headers=admin_auth.header("route-admin", "route-caller"))
    resp = client.post("/v1/admin/rollout", json={"mode": "canary", "canary_percent": 100})
    assert resp.json()["canary_percent"] == 100
    assert _route(client)["policy_version"] == "bandit-candidate"
    client.post("/v1/admin/rollout", json={"mode": "shadow"})
    assert _route(client)["shadow"]["policy_version"] == "bandit-candidate"
    stats = client.get("/v1/admin/rollout").json()["stats"]
    assert stats["shadow_decisions"] == 1
    promoted = client.post("/v1/admin/rollout/promote").json()
    assert promoted["version"] == "bandit-candidate"
    assert _route(client)["policy_version"] == "bandit-candidate"
    assert client.post("/v1/admin/rollout/promote").status_code == 409
    assert client.post("/v1/admin/rollout", json={"mode": "shadow"}).status_code == 409
    assert client.post("/v1/admin/kill-switch?enabled=true").json() == {"kill_switch": True}
    assert _route(client)["mode"] == "kill-switch"


def test_metrics_and_tracing(trained):
    _, _, out = trained
    exporter = InMemorySpanExporter()
    app = create_app(_settings(out), span_exporter=exporter)
    client = TestClient(app)
    explored = [_route(client, f"p-{i}")["explored"] for i in range(200)]
    assert 0 < sum(explored) < 100, "exploration happens, and is the exception"
    client.post("/v1/outcomes", json={"route_id": "r", "success": False, "reason_text": "?"})
    client.post(
        "/v1/route",
        json={
            "request_id": "x",
            "context": CONTEXT,
            "candidates": CANDIDATES[:1],
            "exclude": ["atlas-swift"],
        },
    )
    text = client.get("/metrics").text
    assert f"corridor_route_explored_total {float(sum(explored))}" in text
    assert "corridor_route_decisions_total" in text and "corridor_route_none_available" in text
    assert 'needs_review="True"' in text
    app.state.tracer_provider.force_flush()
    names = {s.name for s in exporter.get_finished_spans()}
    assert any("/v1/route" in n for n in names)
    assert otlp_exporter("http://collector:4318/")._endpoint.endswith("/v1/traces")


def test_settings_from_env_and_builders(monkeypatch, tmp_path, trained):
    monkeypatch.setenv("MODEL_PATH", str(tmp_path / "m" / "policy.npz"))
    monkeypatch.setenv("MODEL_BACKEND", "ONNX")
    monkeypatch.setenv("CANDIDATE_MODEL_PATH", str(tmp_path / "c.npz"))
    monkeypatch.setenv("ROLLOUT_MODE", "shadow")
    monkeypatch.setenv("CANARY_PERCENT", "5")
    monkeypatch.setenv("FEATURE_SERVER_URL", "http://fs:6566")
    monkeypatch.setenv("REASON_NORMALISER", "hf")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel:4318")
    s = Settings.from_env()
    assert s.model_backend == "onnx" and s.fx_model_path == tmp_path / "m" / "fx_forecaster.joblib"
    assert s.candidate_model_path == tmp_path / "c.npz" and s.rollout_mode == "shadow"
    assert s.feature_server_url == "http://fs:6566" and s.otel_endpoint == "http://otel:4318"
    monkeypatch.setattr("app.reasons.load_hf_encoder", lambda name: lambda texts: _unit(texts))
    assert isinstance(build_normaliser(s), EmbeddingNormaliser)
    assert load_forecaster(None).version == "published-table"
    _, _, out = trained
    assert load_policy(out / "policy.npz", "onnx").backend is not None
    app = create_app(s, policy=NeuralLinearPolicy.load(out / "policy.npz"))
    info = TestClient(app).get("/v1/policy").json()
    assert info["health_source"] == "feast" and info["rollout"]["mode"] == "shadow"
    assert main_module.app.title.startswith("Corridor Router")


def _unit(texts):
    import numpy as np

    out = np.ones((len(texts), 4))
    return out / np.linalg.norm(out, axis=1, keepdims=True)


def test_tune_trial_reports_gate_metric(trained, monkeypatch):
    from app import tune as tune_module
    from app.train import log_traffic, train_forecaster

    seen = {}
    monkeypatch.setattr(tune_module.tune, "report", lambda metrics: seen.update(metrics))
    log = log_traffic(300, 2, train_forecaster(100, 2, "fx"))
    tune_module.trial(
        {"epochs": 1, "lr": 3e-3, "prior_precision": 1.0, "hidden": 8, "embed": 4}, log, seed=2
    )
    assert {"dr_low", "dr", "promote"} <= set(seen)
