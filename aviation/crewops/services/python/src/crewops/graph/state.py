"""Live state of every leg and the latest weather, fed by flight.status.v1 and wx.observation.v1 events."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

import pandas as pd

from crewops.data.schema import LEG_COLUMNS, WEATHER_COLUMNS
from crewops.graph.features import normalise_legs, normalise_weather


def as_utc(value: Any) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


class LegState:
    """Keeps the newest record per leg; `known_at` hides every actual time that had not happened yet."""

    def __init__(self) -> None:
        self._legs: dict[str, dict[str, Any]] = {}
        self._weather: dict[tuple[str, str], dict[str, Any]] = {}

    def __len__(self) -> int:
        return len(self._legs)

    def upsert(self, record: dict[str, Any]) -> None:
        """Merge a leg row or a flight.status.v1 event into the state; later fields overwrite earlier ones."""
        leg_id = record["leg_id"]
        row = self._legs.setdefault(leg_id, {c: None for c in LEG_COLUMNS})
        for col in LEG_COLUMNS:
            if col in record and record[col] is not None:
                row[col] = record[col]
        if record.get("status") == "CANCELLED":
            self._legs.pop(leg_id, None)

    def load(self, legs: pd.DataFrame) -> None:
        for record in legs.to_dict("records"):
            self.upsert(record)

    def prune(self, before: pd.Timestamp) -> None:
        """Forget legs that were due to depart, and weather observed, before this time."""
        self._legs = {
            k: v for k, v in self._legs.items() if pd.isna(v["sched_dep"]) or as_utc(v["sched_dep"]) >= before
        }
        self._weather = {k: v for k, v in self._weather.items() if as_utc(k[1]) >= before}

    def add_weather(self, obs: dict[str, Any]) -> None:
        key = (str(obs["station"]), str(pd.Timestamp(obs["observed_at"])))
        self._weather[key] = {c: obs.get(c) for c in WEATHER_COLUMNS}

    def handle(self, topic: str, event: dict[str, Any]) -> None:
        if topic == "flight.status.v1":
            self.upsert(event)
        elif topic == "wx.observation.v1":
            self.add_weather(event)

    def frame(self) -> pd.DataFrame:
        if not self._legs:
            return normalise_legs(pd.DataFrame(columns=LEG_COLUMNS))
        return normalise_legs(pd.DataFrame(list(self._legs.values())))

    def weather(self) -> pd.DataFrame:
        return normalise_weather(pd.DataFrame(list(self._weather.values())) if self._weather else None)

    def known_at(self, as_of: pd.Timestamp | str) -> tuple[pd.DataFrame, pd.DataFrame]:
        return mask_after(self.frame(), as_of), weather_until(self.weather(), as_of)


def mask_after(legs: pd.DataFrame, as_of: pd.Timestamp | str) -> pd.DataFrame:
    """Blank every actual time (and its delay) later than as_of, as a live system would not have it yet."""
    cut = as_utc(as_of)
    df = normalise_legs(legs)
    late_dep = ~(df["act_dep"] <= cut)
    late_arr = ~(df["act_arr"] <= cut)
    df.loc[late_dep, ["act_dep", "dep_delay"]] = [pd.NaT, float("nan")]
    df.loc[late_arr, ["act_arr", "arr_delay"]] = [pd.NaT, float("nan")]
    return df


def weather_until(weather: pd.DataFrame, as_of: pd.Timestamp | str) -> pd.DataFrame:
    cut = as_utc(as_of)
    w = normalise_weather(weather)
    return w[w["observed_at"] <= cut].reset_index(drop=True)
