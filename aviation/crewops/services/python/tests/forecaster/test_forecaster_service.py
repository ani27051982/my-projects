"""The delay-forecaster FastAPI service."""

# Author: Animesh Kumar Dubey
import pandas as pd
from fastapi.testclient import TestClient

from crewops.common import contracts
from crewops.common.bus import MemoryBus
from crewops.common.config import Settings
from crewops.forecaster.bundle import ModelBundle
from crewops.forecaster.service import Forecaster, create_app


def test_service_with_model_and_shadow(bundle_dir, request_body):
    body, later = request_body
    bus = MemoryBus()
    service = Forecaster(str(bundle_dir), str(bundle_dir))
    client = TestClient(create_app(bus=bus, forecaster=service))
    assert client.get("/health/ready").status_code == 200
    info = client.get("/model").json()
    assert info == {
        "ready": True,
        "model_version": "delay-gnn-test",
        "baseline": False,
        "shadow_version": "delay-gnn-test",
    }
    resp = client.post("/forecast", json=body)
    assert resp.status_code == 200
    out = resp.json()
    fc = out["forecast"]
    contracts.validate("delay.forecast.v1", fc)
    assert fc["baseline"] is False and fc["run_id"] == "run-test"
    assert len(fc["forecasts"]) == 3 * later
    assert all(f["p10"] <= f["p50"] <= f["p90"] for f in fc["forecasts"])
    assert out["shadow"]["forecasts"] == fc["forecasts"]  # the same bundle scores identically
    assert bus.messages["delay.forecast.v1"][0]["run_id"] == "run-test"
    assert "crewops_events_total" in client.get("/metrics").text


def test_service_without_model_answers_with_baseline(request_body, tmp_path, monkeypatch):
    body, later = request_body
    monkeypatch.setenv("MODEL_URI", str(tmp_path / "missing"))
    client = TestClient(create_app(Settings()))
    assert client.get("/health/ready").status_code == 503
    out = client.post("/forecast", json={**body, "run_id": None, "horizons": [120]}).json()
    assert out["forecast"]["baseline"] is True and out["forecast"]["model_version"] == "propagation-baseline"
    assert out["forecast"]["run_id"].startswith("run-") and out["shadow"] is None
    assert len(out["forecast"]["forecasts"]) == later
    bad = client.post("/forecast", json={**body, "horizons": [90]})
    assert bad.status_code == 422 and "unsupported" in bad.json()["detail"]
    empty = client.post("/forecast", json={**body, "targets": []}).json()
    assert empty["forecast"]["forecasts"] == []


def test_bundle_without_graph_model_is_not_ready(bundle_dir, request_body, tmp_path):
    body, _ = request_body
    loaded = ModelBundle.load(bundle_dir)
    loaded.gnn = None
    path = loaded.save(tmp_path / "no-gnn")
    service = Forecaster(str(path))
    assert not service.ready() and service.describe()["baseline"] is True
    # the fitted propagation baseline and its calibration still answer
    assert service.fallback.offsets == loaded.propagation.offsets
    out = service.forecast(_request(body))
    assert out["forecast"]["baseline"] is True


def _request(body):
    from crewops.forecaster.service import ForecastRequest

    return ForecastRequest(**{**body, "as_of": pd.Timestamp(body["as_of"]).tz_localize(None).isoformat()})
