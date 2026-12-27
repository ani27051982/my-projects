# Author: Animesh Kumar Dubey
"""The forecaster on the live path: the same prediction from a snapshot as from the raw data, the forecast's own
time in the event, and a newly promoted model picked up while the service runs."""

from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus
from crewops.common.resilience import CircuitBreaker, Retry
from crewops.forecaster import service as fs
from crewops.graph.features import HORIZONS
from crewops.graph.service import GraphBuilder
from crewops.graph.state import mask_after, weather_until


def _day(tiny_data):
    legs, weather = tiny_data
    day = sorted(legs["service_date"].unique())[4]
    return legs[legs["service_date"] == day].reset_index(drop=True), weather


@pytest.mark.parametrize("with_encoder", [False, True])
def test_a_snapshot_predicts_what_the_raw_data_predicts(tiny_data, tiny_bundle, tmp_path, with_encoder):
    legs, weather = _day(tiny_data)
    as_of = legs["sched_dep"].min() + pd.Timedelta(hours=4)
    builder = GraphBuilder(MemoryBus(), tmp_path, encoder=tiny_bundle.encoder if with_encoder else None)
    builder.seed(legs, weather)
    event = builder.build(as_of)
    frame, graph_path = fs.read_snapshot(event["lake_path"])
    got = fs.predict_from_graph(tiny_bundle, frame, graph_path)

    known, wx = mask_after(legs, as_of), weather_until(weather, as_of)
    raw = tiny_bundle.encoder.leg_features(known, wx, HORIZONS, sorted(set(frame["leg_id"])), as_of=as_of)
    table = tiny_bundle.encoder.airport_hours(known, wx, raw["t_min"].min() - 60 * 7, raw["t_min"].max())
    want = pd.DataFrame(tiny_bundle.predict("gnn", raw, table), index=[raw["leg_id"], raw["horizon_min"]])
    want = want.reindex(pd.MultiIndex.from_frame(frame[["leg_id", "horizon_min"]])).to_numpy()
    np.testing.assert_allclose(got, want, atol=1e-3)


@pytest.mark.parametrize("remote", [False, True])
def test_a_snapshot_goes_through_the_lake_as_files_and_as_objects(tiny_data, tiny_bundle, tmp_path, remote):
    """The same through a local folder and an object store address (fsspec's memory://, as s3:// or abfs://)."""
    legs, weather = _day(tiny_data)
    lake = f"memory://lake-{tmp_path.name}" if remote else str(tmp_path)
    builder = GraphBuilder(MemoryBus(), lake)
    builder.seed(legs, weather)
    event = builder.build(legs["sched_dep"].min() + pd.Timedelta(hours=4))
    assert event["lake_path"] == f"{lake}/snapshots/{event['run_id']}"
    forecaster = fs.Forecaster()
    forecaster.bundle = tiny_bundle
    out = forecaster.forecast_snapshot(event)
    assert out["model_version"] == tiny_bundle.version and out["forecasts"]


def test_the_forecast_event_carries_the_time_it_was_made_for(tiny_data, tmp_path, request_body):
    legs, weather = _day(tiny_data)
    as_of = legs["sched_dep"].min() + pd.Timedelta(hours=4)
    builder = GraphBuilder(MemoryBus(), tmp_path)
    builder.seed(legs, weather)
    snapshot = builder.build(as_of)
    out = fs.Forecaster().forecast_snapshot(snapshot)
    assert pd.Timestamp(out["occurred_at"]) == as_of
    body, _ = request_body
    made = TestClient(fs.create_app(forecaster=fs.Forecaster())).post("/forecast", json=body).json()["forecast"]
    assert pd.Timestamp(made["occurred_at"]) == pd.Timestamp(body["as_of"])


def test_a_forecast_request_does_not_read_ahead_of_its_time():
    """Two legs of one tail, nobody late: the second is not predicted late because its inbound has yet to fly."""
    body = {
        "as_of": "2026-06-02T12:00:00Z",
        "legs": [
            {"leg_id": "IN", "tail_no": "N1", "origin": "BOS", "dest": "ATL",
             "sched_dep": "2026-06-02T12:10:00Z", "sched_arr": "2026-06-02T14:20:00Z"},
            {"leg_id": "OUT", "tail_no": "N1", "origin": "ATL", "dest": "MIA",
             "sched_dep": "2026-06-02T16:50:00Z", "sched_arr": "2026-06-02T18:30:00Z"},
        ],
    }  # fmt: skip
    rows = fs.Forecaster().forecast(fs.ForecastRequest(**body))["forecast"]["forecasts"]
    p50 = {r["horizon_min"]: r["p50"] for r in rows if r["leg_id"] == "OUT"}
    calm = {r["horizon_min"]: r["p50"] for r in rows if r["leg_id"] == "IN"}
    assert p50 == calm


class Registry:
    """MLflow in one object: which version each alias names, and the bundle of each version."""

    def __init__(self, bundle):
        self.bundle, self.alias, self.loads, self.down = bundle, {}, [], False

    def version_of(self, uri):
        if self.down:
            raise ConnectionError("mlflow away")
        return self.alias[uri]

    def load(self, uri):
        if self.down:
            raise ConnectionError("mlflow away")
        self.loads.append((uri, self.alias[uri]))
        out = copy.copy(self.bundle)
        out.meta = {**self.bundle.meta, "version": f"v{self.alias[uri]}"}
        return out


def test_a_promoted_model_is_loaded_at_the_next_check(tiny_bundle):
    champion, candidate = "models:/delay-gnn@champion", "models:/delay-gnn@candidate"
    registry, now = Registry(tiny_bundle), {"t": 0.0}
    registry.alias = {champion: "1", candidate: "2"}
    service = fs.Forecaster(
        champion,
        candidate,
        loader=registry.load,
        version_of=registry.version_of,
        check_every_s=300,
        clock=lambda: now["t"],
        breaker=CircuitBreaker("model-registry", failure_threshold=2, reset_timeout=60, clock=lambda: now["t"]),
        retry=Retry(max_attempts=1, retry_on=()),
    )
    assert service.describe()["model_version"] == "v1" and len(registry.loads) == 2
    registry.alias = {champion: "2", candidate: "3"}
    now["t"] = 200
    assert not service.maybe_reload() and service.describe()["model_version"] == "v1"  # not time to look yet
    now["t"] = 301
    assert service.maybe_reload()
    assert (service.describe()["model_version"], service.describe()["shadow_version"]) == ("v2", "v3")
    now["t"] = 602
    assert not service.maybe_reload() and len(registry.loads) == 4  # same versions: nothing is loaded again
    registry.alias[champion], registry.down = "1", True  # a rollback while MLflow is away
    now["t"] = 903
    assert not service.maybe_reload() and service.ready() and service.describe()["model_version"] == "v2"
    registry.down = False
    now["t"] = 1300
    assert service.maybe_reload() and service.describe()["model_version"] == "v1"


def test_only_an_alias_can_change_behind_the_service(tmp_path, tiny_bundle, monkeypatch):
    assert fs.registry_version("") is None and fs.registry_version(str(tmp_path)) is None
    assert fs.registry_version("models:/delay-gnn/3") is None
    from crewops.ml import tracking

    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    bundle = tiny_bundle.save(tmp_path / "bundle")
    for alias in ("champion", "candidate"):
        tracking.register_bundle(bundle, alias=alias, tracking_dir=tmp_path / "mlruns")
    assert fs.registry_version("models:/delay-gnn@champion") == "1"
    assert fs.registry_version("models:/delay-gnn@candidate") == "2"
