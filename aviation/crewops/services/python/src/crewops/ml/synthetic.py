"""A small synthetic network for tests and dry runs: tails flying hub-outstation-hub rotations, delays that
propagate along each rotation, and airport-hour weather shocks. Same columns as the real loaders."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import numpy as np
import pandas as pd

from crewops.data.schema import LEG_COLUMNS, WEATHER_COLUMNS

HUBS = ("EWR", "JFK", "LGA")
OUTSTATIONS = ("BOS", "ORD", "ATL", "DCA")
CARRIERS = ("UA", "B6", "DL")


def synthetic_network(
    days: int = 6, tails: int = 12, legs_per_day: int = 4, day_step: int = 1, start: str = "2013-01-01", seed: int = 0
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Legs (LEG_COLUMNS) and hourly hub weather (WEATHER_COLUMNS) for `days` days, `day_step` days apart."""
    rng = np.random.default_rng(seed)
    base = pd.Timestamp(start, tz="UTC")
    day_starts = [base + pd.Timedelta(days=d * day_step) for d in range(days)]
    # hourly weather and a delay shock per hub-hour, correlated through storms
    hours = pd.DatetimeIndex([d + pd.Timedelta(hours=h) for d in day_starts for h in range(36)]).unique()
    shocks: dict[tuple[str, pd.Timestamp], float] = {}
    wx_rows = []
    for hub in HUBS:
        storm = 0.0
        for stamp in hours:
            storm = max(0.0, 0.8 * storm + rng.normal(0, 1.0) - 0.3)
            shocks[(hub, stamp)] = 12.0 * storm
            wind = 8 + 6 * storm + rng.normal(0, 2)
            wx_rows.append(
                {
                    "station": hub,
                    "observed_at": stamp,
                    "temp_c": 5 + rng.normal(0, 3),
                    "wind_kt": max(wind, 0.0),
                    "gust_kt": max(wind + 5 * storm, 0.0) if storm > 1 else np.nan,
                    "visibility_mi": float(np.clip(10 - 3 * storm, 0.5, 10)),
                    "precip_in": float(max(0.0, 0.02 * storm + rng.normal(0, 0.005))),
                }
            )
    weather = pd.DataFrame(wx_rows, columns=WEATHER_COLUMNS)

    rows = []
    for tail in range(tails):
        tail_no = f"N{100 + tail}SY"
        carrier = CARRIERS[tail % len(CARRIERS)]
        hub = HUBS[tail % len(HUBS)]
        for day in day_starts:
            at = day + pd.Timedelta(hours=11, minutes=int(rng.integers(0, 120)))
            prev_act_arr = None
            here = hub
            for k in range(legs_per_day):
                there = OUTSTATIONS[int(rng.integers(0, len(OUTSTATIONS)))] if here in HUBS else hub
                block = pd.Timedelta(minutes=int(rng.integers(60, 150)))
                sched_dep, sched_arr = at, at + block
                shock = shocks.get((here, sched_dep.floor("h")), 0.0)
                own = float(rng.gamma(1.2, 6.0) - 6.0 + shock)
                act_dep = sched_dep + pd.Timedelta(minutes=own)
                if prev_act_arr is not None:
                    act_dep = max(act_dep, prev_act_arr + pd.Timedelta(minutes=35))
                act_dep = act_dep.floor("min")
                act_arr = (act_dep + block + pd.Timedelta(minutes=float(rng.normal(0, 8)))).floor("min")
                flight = 1000 + tail * 10 + k
                rows.append(
                    {
                        "leg_id": f"{carrier}{flight}-{here}-{sched_dep:%Y%m%dT%H%M}",
                        "tail_no": tail_no,
                        "flight_no": f"{carrier}{flight}",
                        "carrier": carrier,
                        "origin": here,
                        "dest": there,
                        "sched_dep": sched_dep,
                        "sched_arr": sched_arr,
                        "act_dep": act_dep,
                        "act_arr": act_arr,
                        "dep_delay": (act_dep - sched_dep) / pd.Timedelta(minutes=1),
                        "arr_delay": (act_arr - sched_arr) / pd.Timedelta(minutes=1),
                        "service_date": sched_dep.date(),
                    }
                )
                prev_act_arr = act_arr
                at = sched_arr + pd.Timedelta(minutes=int(rng.integers(45, 90)))
                here = there
    legs = pd.DataFrame(rows, columns=LEG_COLUMNS).sort_values("sched_dep").reset_index(drop=True)
    return legs, weather
