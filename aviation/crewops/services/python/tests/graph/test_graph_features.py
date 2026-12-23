"""FeatureEncoder: hand-checked values, encodings, and the leakage guarantee."""

# Author: Animesh Kumar Dubey
import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from crewops.graph.features import (
    AIRPORT_NUMERIC,
    LEG_NUMERIC,
    AirportIndex,
    FeatureEncoder,
    WeatherIndex,
    calendar,
    normalise_legs,
    normalise_weather,
    to_minutes,
)
from crewops.ml.synthetic import synthetic_network


def row(frame, leg_id, h):
    return frame[(frame.leg_id == leg_id) & (frame.horizon_min == h)].iloc[0]


def test_one_row_per_leg_and_horizon(hand_legs, hand_weather):
    f = FeatureEncoder().leg_features(hand_legs, hand_weather)
    assert len(f) == 3 * len(hand_legs)
    assert set(f.horizon_min) == {120, 240, 360}
    assert all(c in f.columns for c in LEG_NUMERIC)
    np.testing.assert_allclose(f.t_min, f.sched_dep_min - f.horizon_min)


def test_previous_leg_known_only_once_it_happened(hand_legs, hand_weather):
    f = FeatureEncoder().leg_features(hand_legs, hand_weather)
    # A3 at 4 h: T = 15:00; A2 departed 14:20 (35 min late) but lands 15:25, after T
    r = row(f, "A3", 240)
    assert r.prev_leg_id == "A2" and r.prev_connects == 1
    assert r.prev_dep_known == 1 and r.prev_dep_delay == 35
    assert r.prev_arr_known == 0 and r.prev_arr_delay == 0
    assert r.prev_arr_est == 35  # departure delay carried forward, above the 15 min lower bound
    assert r.turn_gap_min == 255 and r.turn_slack_min == 215
    assert r.prop_point == 0
    # at 2 h (T = 17:00) A2's 40 min arrival delay is known
    r = row(f, "A3", 120)
    assert r.prev_arr_known == 1 and r.prev_arr_delay == 40
    # at 6 h (T = 13:00) A2 had not been due to leave, so nothing is known about it
    r = row(f, "A3", 360)
    assert r.prev_dep_known == 0 and r.prev_arr_known == 0 and r.prev_dep_lb == 0 and r.prev_arr_est == 0
    # the first leg of a tail has no previous leg
    assert row(f, "A1", 120).prev_exists == 0 and pd.isna(row(f, "A1", 120).prev_leg_id)


def test_lower_bound_when_previous_leg_is_overdue():
    legs = pd.DataFrame(
        [
            {
                "leg_id": "X1",
                "tail_no": "T",
                "carrier": "UA",
                "origin": "EWR",
                "dest": "EWR",
                "sched_dep": "2013-01-02 10:00Z",
                "sched_arr": "2013-01-02 11:00Z",
                "act_dep": "2013-01-02 13:30Z",
                "act_arr": "2013-01-02 14:30Z",
            },
            {
                "leg_id": "X2",
                "tail_no": "T",
                "carrier": "UA",
                "origin": "EWR",
                "dest": "BOS",
                "sched_dep": "2013-01-02 14:00Z",
                "sched_arr": "2013-01-02 15:00Z",
                "act_dep": "2013-01-02 15:00Z",
                "act_arr": "2013-01-02 16:00Z",
            },
        ]
    )
    f = FeatureEncoder().leg_features(legs)
    r = row(f, "X2", 120)  # T = 12:00, X1 overdue by 120 min and not gone
    assert r.prev_dep_known == 0 and r.prev_dep_lb == 120
    assert r.prev_arr_est == 120
    assert r.turn_slack_min == 180 - 40
    assert r.prop_point == 0  # 120 min late, 140 min of slack
    r = row(f, "X2", 240)  # T = 10:00, X1 due now
    assert r.prev_dep_lb == 0
    legs.loc[1, ["sched_dep", "sched_arr"]] = ["2013-01-02 11:30Z", "2013-01-02 12:30Z"]
    legs.loc[1, ["act_dep", "act_arr"]] = ["2013-01-02 14:40Z", "2013-01-02 15:40Z"]
    f = FeatureEncoder().leg_features(legs)
    r = row(f, "X2", 120)  # T = 09:30: nothing known yet, but a 30 min turn is 10 min short of the minimum
    assert r.prev_dep_known == 0 and r.prop_point == 10
    legs.loc[0, "act_dep"] = "2013-01-02 09:00Z"  # an early departure before T counts as known
    legs.loc[0, "act_arr"] = "2013-01-02 09:20Z"
    f = FeatureEncoder().leg_features(legs)
    r = row(f, "X2", 120)
    assert r.prev_dep_known == 1 and r.prev_arr_known == 1 and r.prev_arr_delay == -100


def test_propagation_point_is_positive_on_a_tight_turn():
    legs = pd.DataFrame(
        [
            {
                "leg_id": "Y1",
                "tail_no": "T",
                "carrier": "UA",
                "origin": "BOS",
                "dest": "EWR",
                "sched_dep": "2013-01-02 08:00Z",
                "sched_arr": "2013-01-02 09:00Z",
                "act_dep": "2013-01-02 09:30Z",
                "act_arr": "2013-01-02 10:30Z",
            },
            {
                "leg_id": "Y2",
                "tail_no": "T",
                "carrier": "UA",
                "origin": "EWR",
                "dest": "ORD",
                "sched_dep": "2013-01-02 13:00Z",
                "sched_arr": "2013-01-02 15:00Z",
                "act_dep": "2013-01-02 13:10Z",
                "act_arr": "2013-01-02 15:00Z",
            },
        ]
    )
    f = FeatureEncoder(min_turn=40).leg_features(legs)
    r = row(f, "Y2", 120)  # T = 11:00, Y1 arrived 90 min late; gap 240, slack 200 -> 0
    assert r.prev_arr_delay == 90 and r.prop_point == 0
    legs.loc[1, "sched_dep"] = "2013-01-02 10:00Z"
    legs.loc[1, "act_dep"] = "2013-01-02 11:00Z"
    f = FeatureEncoder(min_turn=40).leg_features(legs)
    r = row(f, "Y2", 120)  # T = 08:00: Y1 not due yet
    assert r.prop_point == 0
    legs.loc[0, ["act_dep", "act_arr"]] = ["2013-01-02 07:50Z", "2013-01-02 07:55Z"]
    f = FeatureEncoder(min_turn=40).leg_features(legs)
    r = row(f, "Y2", 120)
    assert r.prev_arr_known == 1 and r.prop_point == 0  # early arrival
    legs.loc[0, ["sched_dep", "sched_arr", "act_dep", "act_arr"]] = [
        "2013-01-02 05:00Z",
        "2013-01-02 06:00Z",
        "2013-01-02 06:30Z",
        "2013-01-02 07:30Z",
    ]
    f = FeatureEncoder(min_turn=40).leg_features(legs)
    r = row(f, "Y2", 120)  # 90 min late, gap 240 -> slack 200: still absorbed
    assert r.prop_point == 0
    legs.loc[1, "sched_dep"] = "2013-01-02 09:00Z"
    f = FeatureEncoder(min_turn=40).leg_features(legs)
    r = row(f, "Y2", 120)  # T = 07:00: departed 06:30 (90 late), gap 180, slack 140
    assert r.prev_dep_known == 1 and r.prop_point == 0
    f = FeatureEncoder(min_turn=40).leg_features(legs, horizons=(120,))
    legs.loc[0, ["act_dep", "act_arr"]] = ["2013-01-02 08:30Z", "2013-01-02 09:30Z"]
    legs.loc[1, "sched_dep"] = "2013-01-02 10:30Z"
    f = FeatureEncoder(min_turn=40).leg_features(legs, horizons=(120,))
    r = row(f, "Y2", 120)  # T = 08:30: departed 210 late at 08:30, gap 270, slack 230 -> 0
    assert r.prev_dep_delay == 210 and r.prop_point == 0
    legs.loc[1, "sched_dep"] = "2013-01-02 09:45Z"
    f = FeatureEncoder(min_turn=40).leg_features(legs, horizons=(60,))
    r = row(f, "Y2", 60)  # T = 08:45: departed 210 late, gap 225, slack 185 -> 25 min pushed on
    assert r.prop_point == pytest.approx(25)


def test_hidden_inbound_leg_uses_two_turns_and_mirrored_block(hand_legs):
    legs = hand_legs[hand_legs.leg_id.isin(["A1", "A3"])]
    f = FeatureEncoder().leg_features(legs)
    r = row(f, "A3", 120)
    assert r.prev_leg_id == "A1" and r.prev_connects == 0
    assert r.turn_gap_min == 360 and r.turn_slack_min == 360 - 60 - 80


def test_origin_state_and_weather(hand_legs, hand_weather):
    f = FeatureEncoder().leg_features(hand_legs, hand_weather)
    r = row(f, "A3", 360)  # T = 13:00: A1 left 12:30, 30 late
    assert r.origin_recent_count == 1 and r.origin_recent_mean == 30 and r.origin_backlog == 0
    assert r.wx_missing == 1 and np.isnan(r.wind_kt)
    r = row(f, "A3", 240)  # T = 15:00: 14:00 report
    assert r.wind_kt == 10 and r.gust_kt == 10 and r.wx_age_min == 60 and r.wx_missing == 0
    r = row(f, "A3", 120)  # T = 17:00: 16:00 report
    assert r.wind_kt == 25 and r.gust_kt == 35 and r.visibility_mi == 3
    assert row(f, "A2", 120).wx_missing == 1  # no BOS weather


def test_airport_index_counts_and_backlog():
    idx = AirportIndex(
        np.array(["EWR", "EWR", "EWR", "JFK"], dtype=object),
        sched_min=np.array([0.0, 10.0, 20.0, 0.0]),
        act_min=np.array([5.0, np.nan, 50.0, 1.0]),
        dep_delay=np.array([5.0, np.nan, 30.0, 1.0]),
    )
    s = idx.state(np.array(["EWR", "EWR", "LGA"], dtype=object), np.array([30.0, 60.0, 30.0]))
    assert list(s["recent_count"]) == [1, 2, 0]
    assert list(s["recent_mean"]) == [5.0, 17.5, 0.0]
    assert list(s["backlog"]) == [2, 1, 0]


def test_weather_index_staleness_and_empty():
    w = pd.DataFrame(
        {"station": ["EWR"], "observed_at": [pd.Timestamp("2013-01-01 00:00", tz="UTC")], "wind_kt": [950.0]}
    )
    idx = WeatherIndex(w)
    t = to_minutes(pd.Series([pd.Timestamp("2013-01-01 01:00", tz="UTC"), pd.Timestamp("2013-01-01 06:00", tz="UTC")]))
    out = idx.at(np.array(["EWR", "EWR"], dtype=object), t)
    assert list(out["wx_missing"]) == [0.0, 1.0]
    assert out["wind_kt"][0] == 100.0  # impossible readings are capped
    empty = WeatherIndex(None).at(np.array(["EWR"], dtype=object), t[:1])
    assert empty["wx_missing"][0] == 1.0
    assert list(normalise_weather(None).columns) == list(normalise_weather(w).columns)


def test_calendar_uses_local_time(hand_legs):
    t = to_minutes(pd.Series([pd.Timestamp("2013-01-02 19:00", tz="UTC")] * 2))
    cal = calendar(t, np.array(["EWR", "ZZZ"], dtype=object))
    assert cal["hour_local"][0] == 14 and cal["hour_local"][1] == 19  # unknown airport falls back to UTC
    assert cal["dow"][0] == 2 and cal["month"][0] == 1


def test_normalise_legs_fills_delays_and_dates():
    legs = pd.DataFrame(
        [
            {
                "leg_id": "Z",
                "origin": "EWR",
                "dest": "BOS",
                "sched_dep": "2013-01-02T10:00:00",
                "sched_arr": "2013-01-02T11:00:00",
                "act_dep": "2013-01-02T10:12:00",
            }
        ]
    )
    out = normalise_legs(legs)
    assert out.loc[0, "dep_delay"] == 12 and np.isnan(out.loc[0, "arr_delay"])
    assert str(out.loc[0, "service_date"]) == "2013-01-02"
    assert str(out.sched_dep.dt.tz) == "UTC"


def test_targets_and_no_tail():
    legs, weather = synthetic_network(days=1, tails=2, legs_per_day=2)
    legs.loc[0, "tail_no"] = None
    f = FeatureEncoder().leg_features(legs, weather, targets=[legs.leg_id[1]], horizons=(120,))
    assert list(f.leg_id) == [legs.leg_id[1]]
    no_tails = legs.assign(tail_no=None)
    assert FeatureEncoder().leg_features(no_tails, weather).prev_exists.sum() == 0


def test_fit_matrix_tabular_and_round_trip(syn):
    legs, weather = syn
    enc = FeatureEncoder()
    f = enc.leg_features(legs, weather)
    with pytest.raises(RuntimeError):
        enc.matrix(f)
    table = enc.airport_hours(legs, weather, f.t_min.min() - 420, f.t_min.max())
    enc.fit(f, table)
    m, tab = enc.matrix(f), enc.tabular(f)
    names = enc.feature_names()
    assert m.shape == tab.shape == (len(f), len(names))
    assert np.isfinite(m).all() and np.isnan(tab).any()  # HGB keeps missing weather as NaN
    assert abs(m[:, 0].mean()) < 1e-3  # standardised
    other = f.assign(carrier="ZZ")
    assert enc.matrix(other)[:, names.index("carrier=other")].all()
    again = FeatureEncoder.from_dict(enc.to_dict())
    np.testing.assert_array_equal(again.matrix(f), m)
    np.testing.assert_allclose(enc.airport_matrix(table.values[:1, :3]).mean(), 0, atol=5)
    assert FeatureEncoder().airport_matrix(np.ones((1, 2, 3))).dtype == np.float32
    constant = f.assign(block_min=100.0, wind_kt=np.nan)
    enc2 = FeatureEncoder().fit(constant)
    assert enc2.std["block_min"] == 1.0 and enc2.mean["wind_kt"] == 0.0 and not enc2.ah_mean


def test_airport_hour_table_lookups(syn):
    legs, weather = syn
    enc = FeatureEncoder()
    start = to_minutes(legs.sched_dep).min()
    table = enc.airport_hours(legs, weather, start, start + 600)
    assert table.values.shape[2] == len(AIRPORT_NUMERIC) and table.hours == 11
    flat = table.flat_index(
        np.array(["EWR", "EWR", "XXX", "EWR"], dtype=object),
        np.array([table.start_min, table.start_min + 120, table.start_min, table.start_min - 60]),
    )
    assert flat[2] == -1 and flat[3] == -1 and flat[1] - flat[0] == 2
    seq = table.sequences(np.array([flat[0], flat[1]]), 3)
    assert seq.shape == (2, 3, len(AIRPORT_NUMERIC))
    assert (seq[0, :2] == 0).all()  # before the table starts
    np.testing.assert_array_equal(seq[1, -1], table.values.reshape(-1, len(AIRPORT_NUMERIC))[flat[1]])
    win = table.window(table.start_min + 60, table.start_min + 180)
    assert win.hours == 3 and win.start_min == table.start_min + 60
    only = enc.airport_hours(legs, None, start, start, airport_codes=["JFK"])
    assert only.airports == ["JFK"] and only.hours == 1


# ---- leakage -------------------------------------------------------------------------------------------------
def scramble_after(legs, weather, cut_min, seed):
    """Replace every fact that became known after the cut with different values that are still after it."""
    rng = np.random.default_rng(seed)
    legs = normalise_legs(legs)
    for act, delay, sched in (("act_dep", "dep_delay", "sched_dep"), ("act_arr", "arr_delay", "sched_arr")):
        later = to_minutes(legs[act]) > cut_min
        new = pd.to_datetime((cut_min + rng.uniform(1, 600, later.sum())) * 60e9, utc=True).floor("min")
        legs.loc[later, act] = new
        legs.loc[later, delay] = (legs.loc[later, act] - legs.loc[later, sched]) / pd.Timedelta(minutes=1)
    weather = normalise_weather(weather)
    later = to_minutes(weather.observed_at) > cut_min
    for col in ("temp_c", "wind_kt", "gust_kt", "visibility_mi", "precip_in"):
        weather.loc[later, col] = rng.uniform(0, 50, later.sum())
    return legs, weather


LEAK_LEGS, LEAK_WX = synthetic_network(days=2, tails=8, seed=7)
LEAK_SPAN = (to_minutes(LEAK_LEGS.sched_dep).min(), to_minutes(LEAK_LEGS.sched_dep).max())


@settings(max_examples=12, deadline=None)
@given(frac=st.floats(0.05, 0.95), seed=st.integers(0, 1000))
def test_no_feature_uses_information_after_t(frac, seed):
    cut = LEAK_SPAN[0] + frac * (LEAK_SPAN[1] - LEAK_SPAN[0])
    enc = FeatureEncoder()
    before = enc.leg_features(LEAK_LEGS, LEAK_WX)
    legs2, wx2 = scramble_after(LEAK_LEGS, LEAK_WX, cut, seed)
    after = enc.leg_features(legs2, wx2)
    known = before.t_min <= cut
    assert known.any()
    a = before.loc[known, LEG_NUMERIC].to_numpy(dtype=float)
    b = after.loc[known, LEG_NUMERIC].to_numpy(dtype=float)
    np.testing.assert_allclose(a, b, equal_nan=True)
    # the scramble really changed something that a leaky feature would see
    assert not np.allclose(before.y.to_numpy(), after.y.to_numpy())
    ta = enc.airport_hours(LEAK_LEGS, LEAK_WX, LEAK_SPAN[0] - 600, LEAK_SPAN[1])
    tb = enc.airport_hours(legs2, wx2, LEAK_SPAN[0] - 600, LEAK_SPAN[1])
    hours = ta.start_min + 60 * np.arange(ta.hours)
    np.testing.assert_allclose(ta.values[:, hours <= cut], tb.values[:, hours <= cut])
