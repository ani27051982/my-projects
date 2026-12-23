"""A tiny synthetic dataset and a bundle trained on it in a few seconds."""

# Author: Animesh Kumar Dubey
import pandas as pd
import pytest

from crewops.ml.dataset import build_dataset
from crewops.ml.synthetic import synthetic_network
from crewops.ml.train import TrainConfig, train_all

SPLITS = {"train": [1], "val": [2], "calib": [3], "test": [4]}
TINY = TrainConfig(hidden=16, heads=2, max_epochs=2, batch_days=2, threads=2, hgb_max_iter=20)


@pytest.fixture(scope="session")
def tiny_data():
    return synthetic_network(days=8, tails=8, day_step=15, seed=3)


@pytest.fixture(scope="session")
def tiny_ds(tiny_data):
    legs, weather = tiny_data
    return build_dataset(legs, weather, SPLITS)


@pytest.fixture(scope="session")
def tiny_bundle(tiny_ds):
    bundle, _ = train_all(tiny_ds, TINY, version="delay-gnn-test")
    return bundle


@pytest.fixture(scope="session")
def bundle_dir(tiny_bundle, tmp_path_factory):
    return tiny_bundle.save(tmp_path_factory.mktemp("bundle") / "delay-gnn")


@pytest.fixture(scope="session")
def tiny_cfg():
    return TINY


@pytest.fixture(scope="session")
def splits():
    return SPLITS


def _iso(value):
    return None if pd.isna(value) else pd.Timestamp(value).isoformat()


@pytest.fixture(scope="session")
def request_body(tiny_data):
    legs, weather = tiny_data
    day = legs.service_date.iloc[len(legs) // 2]
    day_legs = legs[legs.service_date == day]
    as_of = day_legs.sched_dep.min() + pd.Timedelta(hours=2)
    body_legs = [
        {
            "leg_id": r.leg_id,
            "tail_no": r.tail_no,
            "flight_no": r.flight_no,
            "carrier": r.carrier,
            "origin": r.origin,
            "dest": r.dest,
            "sched_dep": _iso(r.sched_dep),
            "sched_arr": _iso(r.sched_arr),
            "act_dep": _iso(r.act_dep),
            "act_arr": _iso(r.act_arr),
        }
        for r in day_legs.itertuples()
    ]
    wx = weather[(weather.observed_at >= as_of - pd.Timedelta(hours=8)) & (weather.observed_at <= as_of)]
    body_wx = [
        {
            "station": r.station,
            "observed_at": _iso(r.observed_at),
            "wind_kt": r.wind_kt,
            "visibility_mi": r.visibility_mi,
        }
        for r in wx.itertuples()
    ]
    later = sum(pd.Timestamp(leg["sched_dep"]) > as_of for leg in body_legs)
    return {"as_of": as_of.isoformat(), "legs": body_legs, "weather": body_wx, "run_id": "run-test"}, later
