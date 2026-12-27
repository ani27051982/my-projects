# Author: Animesh Kumar Dubey
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import build_normaliser, create_app, load_policy
from app.reasons import RuleNormaliser, VllmNormaliser

CANDIDATES = [
    {
        "route_id": "atlas-swift",
        "partner": "atlas-bank",
        "rail": "SWIFT_GPI",
        "fee_bps": 30,
        "fixed_fee": 12,
        "nominal_hours": 30,
    },
    {
        "route_id": "harbor-swift",
        "partner": "harbor-fx",
        "rail": "SWIFT_GPI",
        "fee_bps": 18,
        "fixed_fee": 6,
        "nominal_hours": 36,
    },
    {
        "route_id": "summit-sepa",
        "partner": "summit-rails",
        "rail": "SEPA_INST",
        "fee_bps": 12,
        "fixed_fee": 3,
        "nominal_hours": 2,
    },
]
CONTEXT = {"corridor": "INR-EUR", "amount": 2500, "hour": 10, "weekday": True}


def _settings(path: Path, kill: bool = False, mode: str = "rules") -> Settings:
    return Settings(path, kill, mode, "http://vllm:8000", "m")


@pytest.fixture
def client(trained):
    _, _, out = trained
    return TestClient(create_app(_settings(out / "policy.npz")))


def _route(client, **extra):
    body = {"request_id": "p-1", "context": CONTEXT, "candidates": CANDIDATES, **extra}
    return client.post("/v1/route", json=body)


def test_health_and_policy_info(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    info = client.get("/v1/policy").json()
    assert info["mode"] == "bandit" and info["version"].startswith("bandit-")
    assert "INR-EUR" in info["known_corridors"] and info["report"]["rows"] == 1500


def test_route_decision(client):
    body = _route(client).json()
    assert body["mode"] == "bandit" and body["route_id"] in {c["route_id"] for c in CANDIDATES}
    assert abs(sum(body["propensities"].values()) - 1) < 1e-4
    assert set(body["predictions"]) == {c["route_id"] for c in CANDIDATES}
    assert body == _route(client).json()  # same request id, same decision


def test_exclude_and_down_partners(client):
    body = _route(client, exclude=["summit-sepa"]).json()
    assert body["route_id"] != "summit-sepa"
    assert body["dropped"] == [{"route_id": "summit-sepa", "reason": "already tried"}]
    for _ in range(40):
        client.post("/v1/outcomes", json={"route_id": "atlas-swift", "success": False})
    health = {h["route_id"]: h for h in client.get("/v1/partners/health").json()}
    assert health["atlas-swift"]["state"] == "down"
    body = _route(client, exclude=["summit-sepa"]).json()
    assert body["route_id"] == "harbor-swift"
    last = _route(client, exclude=["summit-sepa", "harbor-swift"]).json()
    assert last["route_id"] == "atlas-swift", "a doubtful partner is better than none"
    resp = _route(client, exclude=["summit-sepa", "harbor-swift", "atlas-swift"])
    assert resp.status_code == 409


def test_closed_accounts_do_not_count_against_the_partner(client):
    closed = {"route_id": "summit-sepa", "success": False, "status": "HARD_FAILED"}
    for _ in range(40):
        body = client.post("/v1/outcomes", json={**closed, "reason_text": "Account closed"}).json()
    assert body["health"]["state"] == "ok" and body["health"]["observations"] == 0
    assert body["reason"]["iso_code"] == "AC04"


def test_kill_switch_and_rules_without_model(trained, tmp_path):
    _, _, out = trained
    stopped = TestClient(create_app(_settings(out / "policy.npz", kill=True)))
    body = _route(stopped).json()
    assert body["mode"] == "kill-switch" and body["route_id"] == "summit-sepa"
    assert body["propensities"]["summit-sepa"] == 1.0
    no_model = TestClient(create_app(_settings(tmp_path / "missing.npz")))
    assert no_model.get("/v1/policy").json()["mode"] == "rules-no-model"
    assert _route(no_model).json()["policy_version"] == "rules-cheapest-quote"
    killed = TestClient(create_app(_settings(tmp_path / "missing.npz", kill=True)))
    assert killed.get("/v1/policy").json()["mode"] == "kill-switch"


def test_outcomes_and_reasons(client):
    ok = client.post("/v1/outcomes", json={"route_id": "r", "success": True, "latency_ms": 50})
    assert ok.json() == {"health": ok.json()["health"]} and "reason" not in ok.json()
    bad = client.post(
        "/v1/outcomes",
        json={"route_id": "r", "success": False, "reason_text": "Beneficiary account closed"},
    ).json()
    assert bad["reason"]["iso_code"] == "AC04"
    norm = client.post("/v1/reasons/normalise", json={"text": "insufficient funds"}).json()
    assert norm["iso_code"] == "AM04"


def test_validation_errors(client):
    bad = {"request_id": "x", "context": {**CONTEXT, "hour": 30}, "candidates": CANDIDATES}
    assert client.post("/v1/route", json=bad).status_code == 422
    assert client.post("/v1/route", json={**bad, "candidates": []}).status_code == 422


def test_settings_and_builders(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PATH", str(tmp_path / "x.npz"))
    monkeypatch.setenv("ROUTING_KILL_SWITCH", "yes")
    monkeypatch.setenv("REASON_NORMALISER", "VLLM")
    s = Settings.from_env()
    assert s.kill_switch and s.reason_mode == "vllm" and s.model_path == tmp_path / "x.npz"
    assert isinstance(build_normaliser(s), VllmNormaliser)
    assert isinstance(build_normaliser(_settings(tmp_path)), RuleNormaliser)
    assert load_policy(s.model_path) is None and load_policy(None) is None
