"""Real flights: the nycflights13 data (CC0), every 2013 departure from JFK, LGA and EWR.

It is BTS on-time data with tail numbers plus hourly airport weather, packaged on PyPI. Local
times are converted to UTC with each airport's time zone.
"""

# Author: Animesh Kumar Dubey
import importlib.util
from datetime import timedelta
from pathlib import Path

import pandas as pd

from crewops.data import airports
from crewops.data.schema import LEG_COLUMNS, WEATHER_COLUMNS


def _data(name: str) -> str:
    # The package's __init__ imports pkg_resources, which new setuptools no longer ships, so find
    # its data folder without importing it.
    spec = importlib.util.find_spec("nycflights13")
    assert spec is not None and spec.submodule_search_locations
    return str(Path(next(iter(spec.submodule_search_locations))) / "data" / name)


def _local(date: pd.Series, hhmm: pd.Series, zone_of: pd.Series) -> pd.Series:
    hhmm = hhmm.astype(int)
    hours, minutes = hhmm // 100, hhmm % 100
    naive = date + pd.to_timedelta(hours, unit="h") + pd.to_timedelta(minutes, unit="m")
    out = pd.Series(pd.NaT, index=date.index, dtype="datetime64[ns, UTC]")
    for zone, idx in zone_of.groupby(zone_of).groups.items():
        local = naive.loc[idx].dt.tz_localize(zone, ambiguous="NaT", nonexistent="shift_forward")
        out.loc[idx] = local.dt.tz_convert("UTC")
    return out


def load_legs(limit_months: list[int] | None = None) -> pd.DataFrame:
    df = pd.read_csv(_data("flights.csv.zip"))
    if limit_months:
        df = df[df["month"].isin(limit_months)]
    return frame_to_legs(df)


def frame_to_legs(df: pd.DataFrame) -> pd.DataFrame:
    """Rows with year, month, day, sched_dep_time, sched_arr_time (local HHMM), delays, carrier, flight,
    tailnum, origin and dest become legs with UTC times."""
    df = df.dropna(subset=["tailnum", "dep_delay", "arr_delay"])
    # astype(bool): on an empty frame map() keeps the string dtype, and "&" of two string columns fails.
    known = df["dest"].map(airports.known).astype(bool) & df["origin"].map(airports.known).astype(bool)
    df = df[known].copy()
    date = pd.to_datetime(dict(year=df.year, month=df.month, day=df.day))
    df["sched_dep"] = _local(date, df.sched_dep_time, df.origin.map(lambda a: airports.info(a)["tz"]))
    arr = _local(date, df.sched_arr_time, df.dest.map(lambda a: airports.info(a)["tz"]))
    arr = arr.where(arr >= df["sched_dep"], arr + timedelta(days=1))
    df["sched_arr"] = arr
    df = df.dropna(subset=["sched_dep", "sched_arr"])
    df["act_dep"] = df["sched_dep"] + pd.to_timedelta(df["dep_delay"], unit="m")
    df["act_arr"] = df["sched_arr"] + pd.to_timedelta(df["arr_delay"], unit="m")
    df["service_date"] = date.loc[df.index].dt.date
    df["tail_no"] = df["tailnum"]
    df["flight_no"] = df["carrier"] + df["flight"].astype(str)
    df["leg_id"] = (
        df["carrier"] + df["flight"].astype(str) + "-" + df["origin"] + "-" + df["sched_dep"].dt.strftime("%Y%m%dT%H%M")
    )
    df = df.drop_duplicates("leg_id")
    return df[LEG_COLUMNS].sort_values("sched_dep").reset_index(drop=True)


def load_weather() -> pd.DataFrame:
    w = pd.read_csv(_data("weather.csv"))
    stamp = pd.to_datetime(dict(year=w.year, month=w.month, day=w.day, hour=w.hour))
    w["observed_at"] = stamp.dt.tz_localize(
        "America/New_York", ambiguous="NaT", nonexistent="shift_forward"
    ).dt.tz_convert("UTC")
    w = w.dropna(subset=["observed_at"])
    w["station"] = w["origin"]
    w["temp_c"] = (w["temp"] - 32) * 5 / 9
    w["wind_kt"] = w["wind_speed"] * 0.868976
    w["gust_kt"] = w["wind_gust"] * 0.868976
    w["visibility_mi"] = w["visib"]
    w["precip_in"] = w["precip"]
    return w[WEATHER_COLUMNS].sort_values("observed_at").reset_index(drop=True)
