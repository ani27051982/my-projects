# Author: Animesh Kumar Dubey
"""graph-builder service: snapshots from bus state, the SNAPSHOT_EVERY loop, the HTTP API and the wiring."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
import torch
from fastapi.testclient import TestClient

from crewops.common import contracts
from crewops.common.bus import MemoryBus
from crewops.common.config import parse_duration
from crewops.graph import FeatureEncoder
from crewops.graph import service as gs

AS_OF = "2013-01-02 13:00"


def builder(tmp_path, legs=None, weather=None, **kwargs) -> gs.GraphBuilder:
    b = gs.GraphBuilder(MemoryBus(), tmp_path / "lake", horizon_hours=8, **kwargs)
    if legs is not None:
        b.seed(legs, weather)
    return b


def test_parse_duration():
    assert parse_duration("30s") == 30 and parse_duration("5m") == 300 and parse_duration("1h") == 3600
    assert parse_duration("250ms") == 0.25 and parse_duration("45") == 45 and parse_duration(" 2.5M ") == 150
    assert parse_duration(None, 9) == 9 and parse_duration("", 9) == 9 and parse_duration(7) == 7.0
    assert parse_duration("0") == 0
    for bad in ("soon", "5d", "-1s"):
        with pytest.raises(ValueError):
            parse_duration(bad)
    with pytest.raises(ValueError):
        parse_duration(-1)


def test_station_codes_map_icao_to_iata():
    assert gs.station_code("KATL") == "ATL" and gs.station_code("KEWR") == "EWR"
    assert gs.station_code("ATL") == "ATL" and gs.station_code("ZZZZ") == "ZZZZ"


def test_build_writes_the_lake_files_then_publishes(tmp_path, hand_legs, hand_weather):
    early = hand_weather.assign(station="KEWR", observed_at=hand_weather["observed_at"] - pd.Timedelta(hours=2))
    b = builder(tmp_path, hand_legs, early)
    event = b.build(AS_OF)
    contracts.validate(gs.TOPIC, event)
    assert b.bus.messages[gs.TOPIC] == [event] and b.last_event == event
    assert event["legs"] == 4  # A2, A3, B1, C1 depart within 8 h of 13:00; A1 already left
    assert event["as_of"].startswith("2013-01-02T13:00:00") and event["run_id"].startswith("snap-20130102T130000Z")
    out = Path(event["lake_path"])
    assert sorted(p.name for p in out.iterdir()) == ["graph.pt", "legs.parquet"]
    frame = pd.read_parquet(out / "legs.parquet")
    assert set(frame["leg_id"]) == {"A2", "A3", "B1", "C1"} and len(frame) == 12  # three horizons each
    assert (frame["wx_missing"] == 0).any(), "ICAO weather (KEWR) joined the IATA legs (EWR)"
    graph = torch.load(out / "graph.pt", weights_only=False)
    assert graph["leg"].num_nodes == 12
    status = b.status()
    assert status["cycles"] == 1 and status["last_run_id"] == event["run_id"] and status["legs"] == 5


def test_future_actuals_are_hidden_at_the_snapshot_time(tmp_path, hand_legs):
    b = builder(tmp_path, hand_legs)
    event = b.build(AS_OF)
    frame = pd.read_parquet(Path(event["lake_path"]) / "legs.parquet")
    a3 = frame[(frame.leg_id == "A3") & (frame.horizon_min == 120)].iloc[0]
    # A2 departed late at 14:20, after 13:00: unknown at the snapshot, so its departure is not "known"
    assert a3["prev_dep_known"] == 0


def test_events_update_the_state_and_cancelled_legs_drop_out(tmp_path, hand_legs):
    b = builder(tmp_path, hand_legs)
    b.handle(
        "flight.status.v1",
        {
            "leg_id": "C1",
            "tail_no": "N3",
            "origin": "EWR",
            "dest": "DCA",
            "sched_dep": "2013-01-02T19:20:00Z",
            "sched_arr": "2013-01-02T20:30:00Z",
            "status": "CANCELLED",
        },
    )
    b.handle("wx.observation.v1", {"station": "KEWR", "observed_at": "2013-01-02T12:51:00Z", "wind_kt": 30.0})
    assert len(b.state) == 4 and len(b.state.weather()) == 1 and b.state.weather()["station"][0] == "EWR"
    assert b.build(AS_OF)["legs"] == 3
    bus = MemoryBus()
    b.subscribe(bus)
    bus.publish("wx.observation.v1", "KBOS", {"station": "KBOS", "observed_at": "2013-01-02T12:00:00Z"})
    assert "BOS" in set(b.state.weather()["station"])


def test_nothing_in_the_horizon_is_a_skip_not_an_error(tmp_path, hand_legs):
    b = builder(tmp_path, hand_legs)
    assert b.build("2013-01-05 00:00") is None
    assert b.skipped == 1 and "no legs depart within 8h" in b.last_skip and b.bus.messages[gs.TOPIC] == []
    empty = builder(tmp_path)
    assert empty.build(AS_OF) is None


def test_overlapping_builds_are_skipped(tmp_path, hand_legs):
    b = builder(tmp_path, hand_legs)
    b._building.acquire()
    try:
        assert b.build(AS_OF) is None and b.last_skip == "a snapshot is already being built"
    finally:
        b._building.release()


def test_a_failed_cycle_is_counted_and_the_next_carries_on(tmp_path, hand_legs, monkeypatch, caplog):
    b = builder(tmp_path, hand_legs, clock=lambda: datetime(2013, 1, 2, 13, tzinfo=UTC))
    real = gs.write_snapshot
    monkeypatch.setattr(gs, "write_snapshot", lambda *a, **k: (_ for _ in ()).throw(OSError("lake is full")))
    assert b.cycle() is None
    assert b.failures == 1 and "OSError: lake is full" in b.last_error and "snapshot cycle failed" in caplog.text
    monkeypatch.setattr(gs, "write_snapshot", real)
    assert b.cycle() is not None and b.last_error is None and b.cycles == 1


def test_a_training_encoder_is_used_as_is(tmp_path, hand_legs, hand_weather):
    enc = FeatureEncoder()
    frame = enc.leg_features(hand_legs, hand_weather)
    table = enc.airport_hours(hand_legs, hand_weather, frame.t_min.min() - 420, frame.t_min.max())
    enc.fit(frame, table)
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps({"encoder": enc.to_dict()}))
    loaded = gs.load_encoder(str(path))
    assert loaded.mean == enc.mean and gs.load_encoder("") is None
    (tmp_path / "plain.json").write_text(json.dumps(enc.to_dict()))
    assert gs.load_encoder(str(tmp_path / "plain.json")).origins == enc.origins
    b = builder(tmp_path, hand_legs, encoder=loaded)
    b.build(AS_OF)
    assert b.encoder.mean == enc.mean and b.status()["fitted_encoder"] is True


def test_snapshot_loop_runs_on_its_interval_and_stops(tmp_path, hand_legs):
    b = builder(tmp_path, hand_legs, clock=lambda: datetime(2013, 1, 2, 13, tzinfo=UTC))
    done = threading.Event()
    original = b.cycle

    def counted():
        out = original()
        if b.cycles >= 2:
            done.set()
        return out

    b.cycle = counted
    loop = gs.SnapshotLoop(b, every=0.05)
    assert loop.start() and loop.running and not loop.start()
    assert done.wait(30)
    loop.stop()
    assert not loop.running and b.cycles >= 2
    assert gs.SnapshotLoop(b, every=0).start() is False
    gs.SnapshotLoop(b, every=1).stop()  # stopping a loop that never ran is fine


def test_http_api_and_lifespan(tmp_path, hand_legs):
    b = builder(tmp_path, clock=lambda: datetime(2013, 1, 2, 13, tzinfo=UTC))
    started = threading.Event()
    stopped = threading.Event()

    def consume(bootstrap, group, topics, handle, stop, commit):
        assert commit is False
        started.set()
        while not stop():
            time.sleep(0.01)
        stopped.set()

    runners = gs.build_consumers(b, {"KAFKA_BOOTSTRAP": "kafka:9092"}, consume=consume)
    assert [r.topics for r in runners] == [["flight.status.v1", "wx.observation.v1"]]
    assert runners[0].group.startswith("graph-builder-")  # a group of its own: the state is read from the start
    app = gs.create_app(b, every=3600, consumers=runners)
    with TestClient(app) as client:
        assert started.wait(5) and app.state.loop.running
        assert client.get("/health/ready").status_code == 200  # the consumer runs; no legs needed yet
        assert client.get("/state").json()["consumers"][0]["alive"] is True
        assert client.get("/snapshots/latest").status_code == 404
        for leg in hand_legs.to_dict("records"):
            body = {
                "leg_id": leg["leg_id"],
                "tail_no": leg["tail_no"],
                "flight_no": leg["flight_no"],
                "origin": leg["origin"],
                "dest": leg["dest"],
                "sched_dep": leg["sched_dep"].isoformat(),
                "sched_arr": leg["sched_arr"].isoformat(),
                "status": "SCHEDULED",
            }
            assert client.post("/events/flight.status.v1", json=body).json()["accepted"] is True
        wx = {"station": "KEWR", "observed_at": "2013-01-02T12:51:00Z", "visibility_mi": 2.0}
        assert client.post("/events/wx.observation.v1", json=wx).status_code == 200
        assert client.post("/events/wx.observation.v1", json={"station": "KEWR"}).status_code == 422
        assert client.post("/events/roster.changed.v1", json={}).status_code == 404
        assert client.get("/health/ready").status_code == 200
        made = client.post("/snapshots")
        assert made.status_code == 200 and made.json()["legs"] == 4
        assert client.get("/snapshots/latest").json()["run_id"] == made.json()["run_id"]
        assert client.post("/snapshots", params={"as_of": "2013-01-09T00:00:00Z"}).status_code == 409
        state = client.get("/state").json()
        assert state["legs"] == 5 and state["loop_running"] is True and state["snapshot_every_s"] == 3600
        assert "crewops_step_seconds" in client.get("/metrics").text
        cid = client.get("/state", headers={"X-Correlation-Id": "gb-1"}).headers["x-correlation-id"]
        assert cid == "gb-1"
    assert stopped.wait(5) and not app.state.loop.running


def test_ready_without_a_consumer_needs_legs_and_event_clock(tmp_path, hand_legs):
    b = builder(tmp_path)
    with TestClient(gs.create_app(b)) as client:
        assert client.get("/health/ready").status_code == 503
    assert gs.build_consumers(b, {}) == []
    before = datetime.now(UTC)
    assert b.event_clock() >= before  # wall clock until the first event
    b.handle(
        "flight.status.v1",
        {
            "leg_id": "L1",
            "tail_no": "N1",
            "flight_no": "F1",
            "origin": "EWR",
            "dest": "ORD",
            "sched_dep": "2013-01-02T14:00:00Z",
            "sched_arr": "2013-01-02T16:00:00Z",
            "status": "SCHEDULED",
            "occurred_at": "2013-01-02T12:00:00Z",
        },
    )
    b.handle(
        "flight.status.v1",
        {
            "leg_id": "L1",
            "tail_no": "N1",
            "flight_no": "F1",
            "origin": "EWR",
            "dest": "ORD",
            "sched_dep": "2013-01-02T14:00:00Z",
            "sched_arr": "2013-01-02T16:00:00Z",
            "status": "SCHEDULED",
            "occurred_at": "2013-01-02T11:00:00Z",
        },
    )
    assert b.event_clock() == datetime(2013, 1, 2, 12, tzinfo=UTC)
    assert b.status()["event_time"].startswith("2013-01-02T12:00")


def test_wiring_from_the_environment(tmp_path, monkeypatch):
    calls = {}

    def fake_seed(b, seed):
        calls["seed"] = seed
        return datetime(2026, 6, 2, 15, tzinfo=UTC)

    monkeypatch.setattr(gs, "seed_from_sim", fake_seed)
    b, every = gs.build_builder(
        {"LAKE_URI": str(tmp_path), "SNAPSHOT_EVERY": "5m", "HORIZON_HOURS": "4", "SIM_SEED": "11"}
    )
    assert every == 300 and b.horizon_hours == 4 and calls["seed"] == 11 and b.lake_dir == str(tmp_path)
    assert abs((b.clock() - datetime(2026, 6, 2, 15, tzinfo=UTC)).total_seconds()) < 5
    calls.clear()
    b, every = gs.build_builder({"LAKE_URI": str(tmp_path), "KAFKA_BOOTSTRAP": "kafka:9092"}, bus=MemoryBus())
    assert every == 900 and "seed" not in calls and len(b.state) == 0
    b, every = gs.build_builder({"LAKE_URI": str(tmp_path), "SNAPSHOT_EVERY": "0", "SIM_SEED_STATE": "0"})
    assert every == 0 and "seed" not in calls


def test_sim_clock_moves_with_real_time():
    now = {"t": 100.0}
    clock = gs.sim_clock(datetime(2026, 6, 2, 15, tzinfo=UTC), real=lambda: now["t"])
    now["t"] = 130.0
    assert clock() == datetime(2026, 6, 2, 15, 0, 30, tzinfo=UTC)


@pytest.mark.slow
def test_seeded_from_the_simulated_airline(tmp_path):
    b = builder(tmp_path)
    as_of = gs.seed_from_sim(b, seed=7)
    assert len(b.state) > 500 and len(b.state.weather()) > 100
    started = time.perf_counter()
    event = b.build(as_of)
    assert event["legs"] > 50 and time.perf_counter() - started < 30
    frame = pd.read_parquet(Path(event["lake_path"]) / "legs.parquet")
    assert frame["wx_missing"].mean() < 0.5, "simulated METAR stations join the legs"
