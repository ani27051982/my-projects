# Author: Animesh Kumar Dubey
"""The snapshot as a live service needs it: nothing taken as known before it is, legs six hours ahead on a replayed
day, a restart that loses nothing, and old legs dropped."""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import pytest

from crewops.common.bus import MemoryBus
from crewops.data import network_sim as ns
from crewops.graph import service as gs
from crewops.graph.features import HORIZONS, FeatureEncoder
from crewops.ingest.replay import timeline


def _legs(*rows):
    cols = ["leg_id", "tail_no", "origin", "dest", "sched_dep", "sched_arr"]
    frame = pd.DataFrame(rows, columns=cols)
    for c in ("sched_dep", "sched_arr"):
        frame[c] = pd.to_datetime(frame[c], utc=True)
    return frame.assign(flight_no=frame["leg_id"], carrier="CX")


def test_a_leg_far_ahead_knows_nothing_that_has_not_happened_yet():
    """Noon, nobody is late. The 120-minute row of a 16:50 leg would stand at 14:50; seen from noon, the inbound
    leg due at 12:10 is not overdue and the airport has no backlog."""
    legs = _legs(
        ("IN", "N1", "BOS", "ATL", "2026-06-02 12:10", "2026-06-02 14:20"),
        ("OUT", "N1", "ATL", "MIA", "2026-06-02 16:50", "2026-06-02 18:30"),
        ("P1", "N2", "ATL", "ORD", "2026-06-02 13:00", "2026-06-02 15:00"),
        ("P2", "N3", "ATL", "DFW", "2026-06-02 14:00", "2026-06-02 16:00"),
    )
    noon = pd.Timestamp("2026-06-02 12:00", tz="UTC")
    rows = FeatureEncoder().leg_features(legs, None, HORIZONS, ["OUT"], as_of=noon)
    assert (rows["t_min"] <= noon.timestamp() / 60).all()
    for col in ("prop_point", "prev_dep_lb", "prev_arr_est", "origin_backlog"):
        assert (rows[col] == 0).all(), col
    # A horizon the leg has already reached still stands at its own time.
    near = FeatureEncoder().leg_features(legs, None, HORIZONS, ["P1"], as_of=noon)
    assert near["t_min"].tolist() == [noon.timestamp() / 60 - h for h in (60, 180, 300)]


@pytest.fixture(scope="module")
def replayed():
    net = ns.build_network(ns.NetworkConfig(seed=7, days=3))
    sim = ns.simulate_day(net, 1, [ns.Storm("ORD", 15, 4, 120.0)])
    return sim, timeline(sim.actual, ns.observations(sim.weather, seed=7))


def _until(events, at):
    return [(e.topic, e.payload) for e in events if e.at <= at]


def test_a_snapshot_at_noon_holds_the_legs_of_the_next_six_hours(replayed, tmp_path):
    sim, events = replayed
    noon = pd.Timestamp("2026-06-02 16:00", tz="UTC")
    builder = gs.GraphBuilder(MemoryBus(), tmp_path)
    for topic, payload in _until(events, noon):
        builder.handle(topic, payload)
    frame = pd.read_parquet(Path(builder.build(noon)["lake_path"]) / "legs.parquet")
    dep = sim.planned["sched_dep"]
    expected = set(sim.planned.loc[(dep > noon) & (dep <= noon + pd.Timedelta(hours=6)), "leg_id"])
    assert set(frame["leg_id"]) == expected and len(expected) > 60


class Topic:
    """What Kafka keeps: every record, and the committed place of each consumer group."""

    def __init__(self):
        self.records, self.committed = [], {}

    def consume(self, bootstrap, group, topics, handle, stop, commit=True, **options):
        at = self.committed.get(group, 0) if commit else 0
        while not stop():
            while at < len(self.records):
                handle(*self.records[at])
                at += 1
                if commit:
                    self.committed[group] = at
            time.sleep(0.005)


def _run_until_read(builder, topic):
    [runner] = gs.build_consumers(builder, {"KAFKA_BOOTSTRAP": "k:9092", "CONSUMER_GROUP": ""}, topic.consume)
    runner.start()
    deadline = time.monotonic() + 20
    while runner.handled < len(topic.records) and time.monotonic() < deadline:
        time.sleep(0.01)
    runner.stop()
    return runner


def test_a_restart_in_the_middle_of_a_replay_gives_the_same_snapshot(replayed, tmp_path):
    _, events = replayed
    noon = pd.Timestamp("2026-06-02 16:00", tz="UTC")
    topic = Topic()
    topic.records = _until(events, noon)
    first = gs.GraphBuilder(MemoryBus(), tmp_path / "a")
    group = _run_until_read(first, topic).group
    assert group.startswith("graph-builder-")
    restarted = gs.GraphBuilder(MemoryBus(), tmp_path / "b")
    _run_until_read(restarted, topic)
    frames = [pd.read_parquet(Path(b.build(noon)["lake_path"]) / "legs.parquet") for b in (first, restarted)]
    key = ["leg_id", "horizon_min"]
    pd.testing.assert_frame_equal(
        *(f.sort_values(key).reset_index(drop=True) for f in frames)  # same rows whatever the order
    )


def test_legs_and_weather_older_than_two_days_are_dropped(tmp_path):
    builder = gs.GraphBuilder(MemoryBus(), tmp_path)
    builder.seed(
        _legs(
            ("OLD", "N1", "ATL", "BOS", "2026-06-01 12:00", "2026-06-01 14:00"),
            ("NEW", "N1", "BOS", "ATL", "2026-06-04 15:00", "2026-06-04 17:00"),
        ),
        pd.DataFrame([{"station": "ATL", "observed_at": t} for t in ("2026-06-01T12:00:00Z", "2026-06-04T11:51:00Z")]),
    )
    builder.clock = lambda: pd.Timestamp("2026-06-04 13:00", tz="UTC").to_pydatetime()
    assert builder.build("2030-01-01T00:00:00Z") is None  # a mistyped time drops nothing that is still needed
    assert len(builder.state) == 1 and len(builder.state.weather()) == 1
    assert builder.build()["legs"] == 1
