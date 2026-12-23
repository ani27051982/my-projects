"""SnapshotBuilder edges, LegState and the network.snapshot.v1 helper."""

# Author: Animesh Kumar Dubey
import numpy as np
import pandas as pd
import torch

from crewops.common import contracts
from crewops.common.bus import MemoryBus
from crewops.graph import EDGE_TYPES, FeatureEncoder, LegState, SnapshotBuilder, mask_after, snapshot_payload
from crewops.graph.snapshot import INFORMS, PEER, ROTATION, write_snapshot
from crewops.graph.state import weather_until


def fitted(legs, weather):
    enc = FeatureEncoder()
    frame = enc.leg_features(legs, weather)
    table = enc.airport_hours(legs, weather, frame.t_min.min() - 420, frame.t_min.max())
    enc.fit(frame, table)
    return enc, frame, table


def test_hand_built_day_edges(hand_legs, hand_weather):
    enc, frame, table = fitted(hand_legs, hand_weather)
    g = SnapshotBuilder(enc).build(frame, table)
    assert g["leg"].num_nodes == 15
    assert set(g.edge_types) == set(EDGE_TYPES)
    rot = g[ROTATION].edge_index.numpy()
    pairs = {(frame.leg_id[s], frame.leg_id[d], frame.horizon_min[s]) for s, d in rot.T}
    assert ("A1", "A2", 120) in pairs and ("A2", "A3", 360) in pairs
    assert all(frame.horizon_min[s] == frame.horizon_min[d] for s, d in rot.T)
    assert len(pairs) == 2 * 3
    np.testing.assert_allclose(g[ROTATION].edge_attr.numpy().ravel(), frame.turn_gap_min.to_numpy()[rot[1]] / 60)
    peer = {(frame.leg_id[s], frame.leg_id[d]) for s, d in g[PEER].edge_index.numpy().T}
    # B1 (18:50) feeds A3 (19:00), A3 feeds C1 (19:20), B1 is 30 min before C1, never backwards in time
    assert {("B1", "A3"), ("A3", "C1"), ("B1", "C1")} <= peer
    assert ("A3", "B1") not in peer and ("C1", "A3") not in peer
    assert g["airport_hour"].x_seq.shape[1:] == (6, table.values.shape[2])
    assert g[INFORMS].edge_index.shape[1] == 15


def test_every_edge_points_forward_in_time(syn):
    legs, weather = syn
    enc, frame, table = fitted(legs, weather)
    g = SnapshotBuilder(enc, max_peers=3).build(frame, table)
    t = frame.t_min.to_numpy()
    for et in (ROTATION, PEER):
        s, d = g[et].edge_index.numpy()
        assert len(s) and (t[s] <= t[d]).all()
    s, d = g[PEER].edge_index.numpy()
    assert (np.bincount(d) <= 4).all()  # capped
    lead = frame.sched_dep_min.to_numpy()[d] - frame.sched_dep_min.to_numpy()[s]
    assert ((lead >= 0) & (lead <= 30)).all()
    # airport-hour node is the hour containing T, so it ends at or before T
    attr = g[INFORMS].edge_attr.numpy().ravel()
    assert ((attr >= 0) & (attr < 1)).all()
    assert torch.isfinite(g["leg"].x).all() and g["leg"].y_mask.all()


def test_groups_empty_and_unlabelled(syn):
    legs, weather = syn
    enc, frame, table = fitted(legs, weather)
    builder = SnapshotBuilder(enc)
    graphs = builder.build_groups(frame, table)
    assert len(graphs) == frame.service_date.nunique()
    assert sum(g["leg"].num_nodes for g in graphs) == len(frame)
    empty = builder.build(frame.iloc[:0], table)
    assert empty["leg"].num_nodes == 0 and empty["airport_hour"].num_nodes == 0
    assert all(empty[et].edge_index.shape == (2, 0) for et in EDGE_TYPES)
    unlabelled = builder.build(frame.assign(y=np.nan).iloc[:5], table)
    assert not unlabelled["leg"].y_mask.any()


def test_snapshot_payload_and_files(tmp_path, syn):
    legs, weather = syn
    enc, frame, table = fitted(legs, weather)
    g = SnapshotBuilder(enc).build(frame, table)
    payload = write_snapshot(g, frame, tmp_path, "run-1", "2013-01-01T12:00:00")
    contracts.validate("network.snapshot.v1", payload)
    assert payload["legs"] == len(legs) and payload["as_of"].startswith("2013-01-01T12:00:00")
    out = tmp_path / "snapshots" / "run-1"
    assert (out / "legs.parquet").exists() and not (out / "graph.pt.tmp").exists()
    back = torch.load(out / "graph.pt", weights_only=False)
    assert back["leg"].num_nodes == len(frame)
    assert pd.read_parquet(out / "legs.parquet").shape[0] == len(frame)
    bus = MemoryBus()
    bus.publish(
        "network.snapshot.v1",
        "run-2",
        snapshot_payload("run-2", pd.Timestamp("2013-01-01", tz="UTC"), "s3://lake/x", 0),
    )
    assert bus.messages["network.snapshot.v1"][0]["legs"] == 0
    empty = write_snapshot(
        SnapshotBuilder(enc).build(frame.iloc[:0], table),
        frame.iloc[:0],
        tmp_path,
        "run-3",
        "2013-01-01T00:00:00+00:00",
    )
    assert empty["legs"] == 0


def test_leg_state_events_and_masking(hand_legs, hand_weather):
    state = LegState()
    assert state.frame().empty and state.weather().empty
    state.load(hand_legs)
    assert len(state) == 5
    state.handle(
        "flight.status.v1",
        {
            "leg_id": "A3",
            "tail_no": "N1",
            "origin": "EWR",
            "dest": "ORD",
            "sched_dep": "2013-01-02T19:00:00Z",
            "sched_arr": "2013-01-02T21:00:00Z",
            "act_dep": None,
            "status": "SCHEDULED",
        },
    )
    assert state.frame().set_index("leg_id").loc["A3", "dep_delay"] == 40  # a null does not erase what is known
    state.handle("flight.status.v1", {"leg_id": "C1", "status": "CANCELLED"})
    assert len(state) == 4
    for obs in hand_weather.to_dict("records"):
        state.handle("wx.observation.v1", obs)
    state.handle("notam.parsed.v1", {"ignored": True})
    legs, wx = state.known_at("2013-01-02T15:00:00")
    by_id = legs.set_index("leg_id")
    assert by_id.loc["A2", "dep_delay"] == 35 and np.isnan(by_id.loc["A2", "arr_delay"])
    assert pd.isna(by_id.loc["A3", "act_dep"])
    assert len(wx) == 1
    assert len(weather_until(hand_weather, pd.Timestamp("2013-01-02 20:00", tz="Asia/Kolkata"))) == 1  # 14:30 UTC
    assert mask_after(hand_legs, pd.Timestamp("2013-01-03", tz="UTC")).dep_delay.notna().all()
