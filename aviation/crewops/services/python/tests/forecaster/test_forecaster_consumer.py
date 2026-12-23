# Author: Animesh Kumar Dubey
"""delay-forecaster's consumer: network.snapshot.v1 in, delay.forecast.v1 out, with the baseline and the model."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from crewops.common import contracts
from crewops.common.bus import MemoryBus
from crewops.common.config import Settings
from crewops.forecaster import service as fs
from crewops.graph.service import GraphBuilder, seed_from_sim


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    bus = MemoryBus()
    builder = GraphBuilder(bus, tmp_path_factory.mktemp("lake"), horizon_hours=3)
    as_of = seed_from_sim(builder, 7)
    event = builder.build(as_of)
    assert event is not None and event["legs"] > 0
    return event


def test_snapshot_gives_a_baseline_forecast_under_its_run_id(snapshot):
    bus = MemoryBus()
    consumer = fs.SnapshotConsumer(fs.Forecaster(), bus)
    out = consumer.handle("network.snapshot.v1", snapshot)
    assert out["run_id"] == snapshot["run_id"] == consumer.last_run_id
    assert out["baseline"] is True and out["model_version"] == "propagation-baseline"
    legs = {f["leg_id"] for f in out["forecasts"]}
    assert len(legs) == snapshot["legs"] and {f["horizon_min"] for f in out["forecasts"]} == {120, 240, 360}
    assert all(f["p10"] <= f["p50"] <= f["p90"] for f in out["forecasts"])
    contracts.validate("delay.forecast.v1", bus.messages["delay.forecast.v1"][0])


def test_snapshot_scored_by_the_graph_model(snapshot, bundle_dir):
    service = fs.Forecaster(str(bundle_dir))
    assert service.ready()
    out = service.forecast_snapshot(snapshot)
    assert out["baseline"] is False and out["model_version"] == "delay-gnn-test"
    assert len(out["forecasts"]) == 3 * snapshot["legs"]


def test_bad_snapshots_raise_for_the_dead_letter_topic(snapshot, tmp_path):
    service = fs.Forecaster()
    with pytest.raises(Exception):  # noqa: B017 - missing folder: any read error dead-letters the message
        service.forecast_snapshot({**snapshot, "lake_path": str(tmp_path / "gone")})
    import pandas as pd

    pd.DataFrame({"leg_id": ["x"]}).to_parquet(tmp_path / "legs.parquet")
    with pytest.raises(ValueError, match="lacks columns"):
        service.forecast_snapshot({**snapshot, "lake_path": str(tmp_path)})
    with pytest.raises(Exception, match="required"):
        service.forecast_snapshot({"run_id": "x"})


def test_no_model_configured_is_ready_but_a_missing_model_is_not(tmp_path):
    assert fs.Forecaster().ready()
    assert not fs.Forecaster(str(tmp_path / "missing")).ready()


def test_consumer_wiring_and_readiness(snapshot):
    calls = []

    def consume(bootstrap, group, topics, handle, stop):
        calls.append((bootstrap, group, topics))
        handle("network.snapshot.v1", snapshot)
        while not stop():
            time.sleep(0.01)

    bus = MemoryBus()
    forecaster = fs.Forecaster()
    assert fs.build_consumers(forecaster, bus, {}) == []
    runners = fs.build_consumers(
        forecaster, bus, {"KAFKA_BOOTSTRAP": "k:9092", "CONSUMER_GROUP": "df"}, consume=consume
    )
    app = fs.create_app(Settings(), bus, forecaster, runners)
    with TestClient(app) as client:
        deadline = time.monotonic() + 10
        while not bus.messages["delay.forecast.v1"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert calls == [("k:9092", "df", ["network.snapshot.v1"])]
        assert client.get("/health/ready").status_code == 200
        model = client.get("/model").json()
        assert model["consumers"][0]["handled"] == 1 and model["consumers"][0]["alive"] is True
    assert bus.messages["delay.forecast.v1"][0]["run_id"] == snapshot["run_id"]
    assert not runners[0].alive
    with TestClient(fs.create_app(Settings(), bus, forecaster, runners[:0])) as client:
        assert "consumers" not in client.get("/model").json()


def test_graph_scores_are_calibrated_only_when_the_bundle_has_a_graph_calibration(snapshot, bundle_dir):
    import copy

    import numpy as np

    bundle = fs.Forecaster(str(bundle_dir)).bundle
    frame, graph_path = fs.read_snapshot(snapshot["lake_path"])
    calibrated = fs.predict_from_graph(bundle, frame, graph_path)
    uncalibrated = copy.copy(bundle)
    uncalibrated.conformal = {k: v for k, v in bundle.conformal.items() if k != "gnn"}
    raw = fs.predict_from_graph(uncalibrated, frame, graph_path)
    assert raw.shape == calibrated.shape == (len(frame), 3)
    expected = bundle.conformal["gnn"].apply(raw, frame["horizon_min"].to_numpy())
    np.testing.assert_allclose(calibrated, expected, rtol=1e-6)
