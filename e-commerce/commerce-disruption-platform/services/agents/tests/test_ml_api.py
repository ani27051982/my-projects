# Author: Animesh Kumar Dubey
"""HTTP contracts of the event assessment, forecast and explained risk endpoints."""

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.anomaly import AnomalyDetector
from app.risk import RiskModelUnavailableError

HEADERS = {"X-Service-Token": "unit-token"}


def event(**overrides):
    payload = {
        "tenant_id": "tenant-a",
        "event_id": "evt-1",
        "source": "carrier",
        "disruption_type": "supplier_delay",
        "entity_id": "carrier-west",
        "summary": "Carrier hub outage: all parcel pickups halted immediately.",
        "occurred_at": "2026-12-19T10:00:00Z",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    monkeypatch.setattr(main, "anomaly_detector", AnomalyDetector())
    return TestClient(main.app)


def test_event_assessment_contract(client):
    response = client.post("/internal/v1/events/assess", headers=HEADERS, json=event())
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"triage", "anomaly"}
    assert set(body["triage"]) == {
        "urgency",
        "urgency_score",
        "category",
        "category_score",
        "category_matches_declared",
        "provider",
        "model",
    }
    assert set(body["anomaly"]) == {"score", "is_anomaly", "model"}
    assert body["triage"]["urgency"] == "urgent"
    assert body["triage"]["category"] == "carrier_outage"
    assert body["triage"]["category_matches_declared"] is False
    assert body["triage"]["provider"] == "keyword"
    assert 0 <= body["anomaly"]["score"] <= 1
    assert body["anomaly"]["model"] == "isolation-forest-synthetic-v1"


def test_event_assessment_requires_service_token(client):
    response = client.post("/internal/v1/events/assess", json=event())
    assert response.status_code == 401


@pytest.mark.parametrize(
    "summary",
    ["\x00\x07\x1b[31m", "💥🔥" * 1_000, "' OR 1=1; --", "{}" * 2_000, "   ", "\u202e\u200b" * 50],
)
def test_odd_text_never_breaks_assessment(client, summary):
    response = client.post(
        "/internal/v1/events/assess", headers=HEADERS, json=event(summary=summary)
    )
    assert response.status_code == 200
    assert response.json()["triage"]["category"] in {
        "supplier_delay",
        "carrier_outage",
        "warehouse_backlog",
        "inventory_shortage",
        "other",
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"summary": "x" * 4_001},
        {"summary": ""},
        {"source": "pos"},
        {"disruption_type": "flood"},
        {"occurred_at": "yesterday"},
        {"unexpected": "field"},
    ],
)
def test_event_assessment_validates_input(client, overrides):
    response = client.post("/internal/v1/events/assess", headers=HEADERS, json=event(**overrides))
    assert response.status_code == 422


def test_failing_triage_provider_falls_back_to_keywords(client, monkeypatch):
    class Broken:
        def classify(self, summary, declared):
            raise RuntimeError("model crashed")

    monkeypatch.setattr(main, "event_triage", Broken())
    response = client.post("/internal/v1/events/assess", headers=HEADERS, json=event())
    assert response.status_code == 200
    assert response.json()["triage"]["provider"] == "keyword"


def test_unexpected_assessment_failure_is_retryable_and_hides_details(client, monkeypatch):
    class Broken:
        def assess(self, *args):
            raise RuntimeError("tenant tenant-a internal state")

    monkeypatch.setattr(main, "anomaly_detector", Broken())
    response = client.post("/internal/v1/events/assess", headers=HEADERS, json=event())
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "EVENT_ASSESSMENT_UNAVAILABLE"
    assert "internal state" not in response.text


def test_forecast_endpoint(client):
    response = client.post(
        "/internal/v1/forecasts",
        headers=HEADERS,
        json={"on_hand_units": 240, "daily_demand_units": 480, "carrier_delay_hours": 12},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "hours_until_stockout",
        "delivery_delay_hours",
        "stockout_within_horizon",
        "stockout_before_inbound",
        "horizon_hours",
        "model",
        "synthetic_training",
    }
    assert set(body["hours_until_stockout"]) == {"p10", "p50", "p90"}


def test_forecast_endpoint_auth_and_validation(client, monkeypatch):
    payload = {"on_hand_units": 1, "daily_demand_units": 1}
    assert client.post("/internal/v1/forecasts", json=payload).status_code == 401
    bad = {**payload, "carrier_delay_hours": 9_000}
    assert client.post("/internal/v1/forecasts", headers=HEADERS, json=bad).status_code == 422
    extra = {**payload, "tenant_secret": 1}
    assert client.post("/internal/v1/forecasts", headers=HEADERS, json=extra).status_code == 422
    monkeypatch.setattr(
        main.forecaster, "predict", lambda features: (_ for _ in ()).throw(ValueError("range"))
    )
    response = client.post("/internal/v1/forecasts", headers=HEADERS, json=payload)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_FORECAST_FEATURES"


def test_risk_score_includes_explanations_and_maps_unavailable_model(client, monkeypatch):
    payload = {
        "inventory_coverage_hours": 12,
        "supplier_delay_hours": 24,
        "carrier_delay_hours": 2,
        "warehouse_backlog_orders": 50,
        "daily_demand_units": 100,
    }
    body = client.post("/internal/v1/risk/score", headers=HEADERS, json=payload).json()
    assert body["explanations"]["method"] == "linear_shap"
    assert len(body["explanations"]["contributions"]) == 5
    monkeypatch.setattr(
        main.risk_scorer,
        "predict",
        lambda features: (_ for _ in ()).throw(RiskModelUnavailableError("down")),
    )
    response = client.post("/internal/v1/risk/score", headers=HEADERS, json=payload)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "RISK_MODEL_UNAVAILABLE"
