"""Tests for the synthetic multi-hub airline."""
# Author: Animesh Kumar Dubey
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from crewops.common import contracts
from crewops.common.bus import envelope
from crewops.data import airports
from crewops.data import network_sim as ns
from crewops.data.schema import LEG_COLUMNS, WEATHER_COLUMNS


@pytest.fixture(scope="module")
def net():
    return ns.build_network(ns.NetworkConfig(seed=3, days=3))


def test_schedule_shape_and_determinism(net):
    again = ns.build_network(ns.NetworkConfig(seed=3, days=3))
    pd.testing.assert_frame_equal(net.legs, again.legs)
    assert list(net.legs.columns) == LEG_COLUMNS
    per_day = net.legs.groupby("service_date").size()
    assert len(per_day) == 3 and per_day.between(280, 420).all()
    assert net.legs["leg_id"].is_unique
    assert (net.legs["sched_arr"] > net.legs["sched_dep"]).all()
    assert net.legs["act_dep"].isna().all()
    assert set(net.tails["hub"]) <= set(ns.HUBS)
    assert len(net.tails) == 72
    per_tail_day = net.legs.groupby(["tail_no", "service_date"]).size()
    assert per_tail_day.max() <= 6 and per_tail_day.median() >= 3


def test_rotations_are_continuous_with_turns_and_layovers(net):
    hub = dict(zip(net.tails["tail_no"], net.tails["hub"], strict=True))
    for tail, grp in net.legs.groupby("tail_no"):
        rows = list(grp.sort_values("sched_dep").itertuples(index=False))
        assert rows[0].origin == hub[tail]
        for a, b in zip(rows[:-1], rows[1:], strict=False):
            assert a.dest == b.origin
            gap = b.sched_dep - a.sched_arr
            if a.service_date == b.service_date:
                assert gap >= timedelta(minutes=ns.min_turn(b.origin) + 5)
            elif a.dest != hub[tail]:
                assert gap >= ns.LAYOVER
        for r in rows:
            assert hub[tail] in (r.origin, r.dest)
            assert ns.great_circle_km(r.origin, r.dest) <= ns.MAX_LEG_KM
            minutes = (r.sched_arr - r.sched_dep).total_seconds() / 60
            assert minutes == ns.block_minutes(r.origin, r.dest)


def test_geometry_helpers():
    assert 900 < ns.great_circle_km("ATL", "ORD") < 1000
    assert ns.block_minutes("ATL", "ORD") % 5 == 0
    assert ns.min_turn("ATL") == ns.MIN_TURN_HUB and ns.min_turn("BOS") == ns.MIN_TURN_SPOKE
    assert all(airports.known(a) for a in (*ns.HUBS, *ns.SPOKES))


def test_rotations_propagate_through_slack():
    tail = np.array(["A", "A", "A", "B"])
    dep = np.array([0, 7200, 14400, 0], dtype=float)
    arr = np.array([3600, 10800, 18000, 3600], dtype=float)
    rot = ns.Rotations(tail, dep, arr, np.array(["ATL", "BOS", "ATL", "ORD"]))
    assert list(rot.prev) == [-1, 0, 1, -1]
    assert rot.slack[1] == 60 - ns.MIN_TURN_SPOKE and rot.slack[2] == 60 - ns.MIN_TURN_HUB
    own = np.array([[90.0, 0.0, 0.0, 5.0], [0.0, 0.0, 0.0, 0.0]])
    block = np.array([[0.0, 10.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0]])
    d, a = rot.propagate(own, block)
    assert d[0, 1] == pytest.approx(90 - 25)
    assert a[0, 1] == pytest.approx(75)
    assert d[0, 2] == pytest.approx(75 - 15)
    assert d[0, 3] == 5 and np.all(d[1] == 0)


def test_forced_storm_raises_intensity(net):
    calm = ns.weather_day(net, 1)
    stormy = ns.weather_day(net, 1, [ns.Storm("ATL", 15, 4, 100.0)])
    local = stormy["hour"].dt.tz_convert("America/New_York")
    hit = (stormy["airport"] == "ATL") & local.dt.hour.between(15, 18) & (local.dt.date == net.day(1))
    assert hit.sum() == 4
    assert (stormy.loc[hit, "intensity"] - calm.loc[hit, "intensity"] >= 59).all()
    assert (stormy.loc[~hit, "intensity"] == calm.loc[~hit, "intensity"]).all()


def test_simulated_day_delays_and_forecasts(net):
    sim = ns.simulate_day(net, 1, [ns.Storm("ORD", 14, 3, 90.0)])
    a = sim.actual
    assert sim.service_date == net.day(1) and sim.storms
    assert (a["act_dep"] == a["sched_dep"] + pd.to_timedelta(a["dep_delay"], unit="m")).all()
    assert (a["act_arr"] == a["sched_arr"] + pd.to_timedelta(a["arr_delay"], unit="m")).all()
    rot = ns.Rotations.from_frame(a)
    has = rot.prev >= 0
    assert (a["dep_delay"].to_numpy()[has] >= a["arr_delay"].to_numpy()[rot.prev[has]] - rot.slack[has] - 1).all()
    stormy = a[(a["origin"] == "ORD") & a["sched_dep"].dt.tz_convert("America/Chicago").dt.hour.between(15, 15)]
    assert stormy["dep_delay"].mean() > a["dep_delay"].median()
    f = sim.forecasts
    assert set(f["horizon_min"]) == set(ns.HORIZONS)
    assert (f["p10"] <= f["p50"]).all() and (f["p50"] <= f["p90"]).all()
    payload = ns.forecast_payload(f[f["horizon_min"] == 120].head(20), "run-1")
    contracts.validate("delay.forecast.v1", envelope(payload))
    assert len(payload["forecasts"]) == 20 and payload["baseline"] is False


def test_observations_follow_the_shocks(net):
    weather = ns.weather_day(net, 0, [ns.Storm("DFW", 16, 2, 80.0)])
    obs = ns.observations(weather, seed=1)
    assert list(obs.columns) == WEATHER_COLUMNS
    assert obs["station"].str.startswith("K").all()
    storm = obs.merge(weather.assign(station=weather["airport"].map(lambda x: airports.info(x)["icao"]),
                                     observed_at=weather["hour"] + pd.Timedelta(minutes=51)),
                      on=["station", "observed_at"])
    wet = storm["intensity"] > 20
    assert wet.any()
    assert (storm.loc[wet, "visibility_mi"] < 5).all() and (storm.loc[~wet, "visibility_mi"] == 10).all()


def test_empty_frames_are_handled():
    legs = ns.build_network(ns.NetworkConfig(seed=1, days=1, n_tails=1)).legs.head(0)
    weather = pd.DataFrame({"airport": [], "hour": pd.to_datetime([], utc=True), "intensity": [], "shared": []})
    q = ns.forecast_quantiles(legs, weather, seed=0, horizons=(120,))
    assert q.empty
    rot = ns.Rotations.from_frame(legs)
    assert rot.levels == []
