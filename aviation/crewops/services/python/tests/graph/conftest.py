"""Small hand-built and synthetic flight frames for the graph tests."""

# Author: Animesh Kumar Dubey
import pandas as pd
import pytest

from crewops.ml.synthetic import synthetic_network


def leg(leg_id, tail, origin, dest, dep, arr, act_dep=None, act_arr=None, carrier="UA"):
    return {
        "leg_id": leg_id,
        "tail_no": tail,
        "flight_no": leg_id,
        "carrier": carrier,
        "origin": origin,
        "dest": dest,
        "sched_dep": pd.Timestamp(dep, tz="UTC"),
        "sched_arr": pd.Timestamp(arr, tz="UTC"),
        "act_dep": pd.Timestamp(act_dep, tz="UTC") if act_dep else pd.NaT,
        "act_arr": pd.Timestamp(act_arr, tz="UTC") if act_arr else pd.NaT,
    }


@pytest.fixture
def hand_legs():
    """Tail N1 flies EWR-BOS (late), BOS-EWR, then EWR-ORD; N2 and N3 depart EWR near N1's last leg."""
    return pd.DataFrame(
        [
            leg(
                "A1", "N1", "EWR", "BOS", "2013-01-02 12:00", "2013-01-02 13:00", "2013-01-02 12:30", "2013-01-02 13:40"
            ),
            leg(
                "A2", "N1", "BOS", "EWR", "2013-01-02 13:45", "2013-01-02 14:45", "2013-01-02 14:20", "2013-01-02 15:25"
            ),
            leg(
                "A3", "N1", "EWR", "ORD", "2013-01-02 19:00", "2013-01-02 21:00", "2013-01-02 19:40", "2013-01-02 21:30"
            ),
            leg(
                "B1",
                "N2",
                "EWR",
                "ATL",
                "2013-01-02 18:50",
                "2013-01-02 21:00",
                "2013-01-02 18:55",
                "2013-01-02 21:05",
                carrier="DL",
            ),
            leg(
                "C1",
                "N3",
                "EWR",
                "DCA",
                "2013-01-02 19:20",
                "2013-01-02 20:30",
                "2013-01-02 19:20",
                "2013-01-02 20:25",
                carrier="B6",
            ),
        ]
    )


@pytest.fixture
def hand_weather():
    return pd.DataFrame(
        [
            {
                "station": "EWR",
                "observed_at": pd.Timestamp("2013-01-02 14:00", tz="UTC"),
                "temp_c": 1.0,
                "wind_kt": 10.0,
                "gust_kt": None,
                "visibility_mi": 10.0,
                "precip_in": 0.0,
            },
            {
                "station": "EWR",
                "observed_at": pd.Timestamp("2013-01-02 16:00", tz="UTC"),
                "temp_c": 2.0,
                "wind_kt": 25.0,
                "gust_kt": 35.0,
                "visibility_mi": 3.0,
                "precip_in": 0.1,
            },
        ]
    )


@pytest.fixture(scope="session")
def syn():
    return synthetic_network(days=3, tails=6, seed=1)
