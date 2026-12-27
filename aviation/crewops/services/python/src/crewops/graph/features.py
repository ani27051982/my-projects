"""Leak-free features for a flight leg at a forecast horizon, shared by training and serving.

For a leg with scheduled departure S and a horizon h, every feature is computed from what was known at
T = S - h: an actual time counts only when it is at or before T, a weather report only when it was
observed at or before T, and the leg's own outcome is never read. A live snapshot stands at its own time
(`as_of`): a leg whose T is still ahead is seen from now, so nothing is taken for late that merely has not
happened yet. Times are handled as float minutes since the Unix epoch so the whole year can be encoded with NumPy
in a few seconds.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from crewops.data import airports
from crewops.data.schema import LEG_COLUMNS, WEATHER_COLUMNS

HORIZONS: tuple[int, ...] = (120, 240, 360)
RECENT_WINDOW_MIN = 60
MIN_TURN_MIN = 40
PEER_WINDOW_MIN = 30
WX_STALE_MIN = 180
WX_FIELDS = ("wind_kt", "gust_kt", "visibility_mi", "precip_in", "temp_c")
EPOCH = pd.Timestamp("1970-01-01", tz="UTC")

LEG_NUMERIC = [
    "horizon_h",
    "block_min",
    "sched_peers",
    "prev_exists",
    "prev_connects",
    "turn_gap_min",
    "turn_slack_min",
    "prev_dep_known",
    "prev_dep_delay",
    "prev_dep_lb",
    "prev_arr_known",
    "prev_arr_delay",
    "prev_arr_est",
    "prop_point",
    "origin_recent_mean",
    "origin_recent_count",
    "origin_backlog",
    *WX_FIELDS,
    "wx_age_min",
    "wx_missing",
    "hour_local",
    "hour_sin",
    "hour_cos",
    "dow",
    "dow_sin",
    "dow_cos",
    "month",
    "month_sin",
    "month_cos",
]
AIRPORT_NUMERIC = [
    "recent_mean",
    "recent_count",
    "backlog",
    *WX_FIELDS,
    "wx_missing",
    "hour_sin",
    "hour_cos",
    "dow_sin",
    "dow_cos",
]
META = [
    "leg_id",
    "horizon_min",
    "t_min",
    "sched_dep_min",
    "origin",
    "dest",
    "tail_no",
    "carrier",
    "service_date",
    "prev_leg_id",
    "turn_gap_min",
    "y",
]


def to_minutes(values: pd.Series) -> np.ndarray:
    """Timestamps (any zone, or naive meaning UTC) to float minutes since the epoch; missing becomes NaN."""
    s = pd.to_datetime(values, utc=True)
    return ((s - EPOCH) / pd.Timedelta(minutes=1)).to_numpy(dtype=float, na_value=np.nan)


def normalise_legs(legs: pd.DataFrame) -> pd.DataFrame:
    """Legs with every LEG_COLUMNS column, UTC times, delays filled from times where only times are given."""
    df = legs.copy()
    for col in LEG_COLUMNS:
        if col not in df.columns:
            df[col] = np.nan
    for col in ("sched_dep", "sched_arr", "act_dep", "act_arr"):
        df[col] = pd.to_datetime(df[col], utc=True)
    for delay, act, sched in (("dep_delay", "act_dep", "sched_dep"), ("arr_delay", "act_arr", "sched_arr")):
        derived = (df[act] - df[sched]) / pd.Timedelta(minutes=1)
        df[delay] = pd.to_numeric(df[delay], errors="coerce").fillna(derived)
    missing_date = df["service_date"].isna()
    if missing_date.any():
        dates = df["service_date"].astype(object)
        dates[missing_date] = df.loc[missing_date, "sched_dep"].dt.date
        df["service_date"] = dates
    return df[LEG_COLUMNS].reset_index(drop=True)


def normalise_weather(weather: pd.DataFrame | None) -> pd.DataFrame:
    if weather is None or len(weather) == 0:
        empty = pd.DataFrame({c: pd.Series(dtype=float) for c in WEATHER_COLUMNS})
        return empty.astype({"station": object, "observed_at": "datetime64[ns, UTC]"})
    w = weather.copy()
    for col in WEATHER_COLUMNS:
        if col not in w.columns:
            w[col] = np.nan
    w["observed_at"] = pd.to_datetime(w["observed_at"], utc=True)
    return w[WEATHER_COLUMNS]


def _zone(code: str) -> str:
    return airports.info(code)["tz"] if isinstance(code, str) and airports.known(code) else "UTC"


def calendar(stamps_min: np.ndarray, codes: np.ndarray) -> dict[str, np.ndarray]:
    """Local hour, weekday and month (with cyclic encodings) at each airport's own time zone."""
    stamps = pd.to_datetime(pd.Series(stamps_min * 60e9, dtype="float64").round().astype("int64"), utc=True)
    hour = np.zeros(len(stamps_min))
    dow = np.zeros(len(stamps_min))
    month = np.ones(len(stamps_min))
    codes_s = pd.Series(codes, dtype=object).fillna("")
    for code, idx in codes_s.groupby(codes_s).groups.items():
        local = stamps.loc[idx].dt.tz_convert(_zone(code))
        hour[idx] = (local.dt.hour + local.dt.minute / 60).to_numpy()
        dow[idx] = local.dt.day_of_week.to_numpy()
        month[idx] = local.dt.month.to_numpy()
    return {
        "hour_local": hour,
        "hour_sin": np.sin(2 * np.pi * hour / 24),
        "hour_cos": np.cos(2 * np.pi * hour / 24),
        "dow": dow,
        "dow_sin": np.sin(2 * np.pi * dow / 7),
        "dow_cos": np.cos(2 * np.pi * dow / 7),
        "month": month,
        "month_sin": np.sin(2 * np.pi * (month - 1) / 12),
        "month_cos": np.cos(2 * np.pi * (month - 1) / 12),
    }


class AirportIndex:
    """Departures per airport, sorted, to answer 'what had happened at this airport by time t' quickly."""

    def __init__(
        self,
        origins: np.ndarray,
        sched_min: np.ndarray,
        act_min: np.ndarray,
        dep_delay: np.ndarray,
        window: float = RECENT_WINDOW_MIN,
    ) -> None:
        self.window = window
        self._by_airport: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        origins = pd.Series(origins, dtype=object)
        for code, idx in origins.groupby(origins).groups.items():
            idx = np.asarray(idx)
            act = act_min[idx].copy()
            delay = dep_delay[idx].copy()
            # Not departed (or not yet known) sorts after every query time.
            missing = ~np.isfinite(act) | ~np.isfinite(delay)
            act[missing] = np.inf
            delay[missing] = 0.0
            order = np.argsort(act, kind="stable")
            act, delay = act[order], delay[order]
            csum = np.concatenate([[0.0], np.cumsum(delay)])
            self._by_airport[code] = (act, csum, np.sort(sched_min[idx]))

    def state(self, codes: np.ndarray, t: np.ndarray) -> dict[str, np.ndarray]:
        """Mean delay and count of departures in (t - window, t], and the backlog: legs scheduled by t not yet gone."""
        n = len(t)
        mean, count, backlog = np.zeros(n), np.zeros(n), np.zeros(n)
        codes_s = pd.Series(codes, dtype=object)
        for code, idx in codes_s.groupby(codes_s).groups.items():
            if code not in self._by_airport:
                continue
            idx = np.asarray(idx)
            act, csum, sched = self._by_airport[code]
            tt = t[idx]
            hi = np.searchsorted(act, tt, side="right")
            lo = np.searchsorted(act, tt - self.window, side="right")
            cnt = hi - lo
            total = csum[hi] - csum[lo]
            mean[idx] = np.where(cnt > 0, total / np.maximum(cnt, 1), 0.0)
            count[idx] = cnt
            backlog[idx] = np.maximum(np.searchsorted(sched, tt, side="right") - hi, 0)
        return {"recent_mean": mean, "recent_count": count, "backlog": backlog}


class WeatherIndex:
    """Latest observation at or before t for each station."""

    def __init__(self, weather: pd.DataFrame) -> None:
        self._by_station: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        w = normalise_weather(weather)
        if len(w) == 0:
            return
        w = w.assign(_t=to_minutes(w["observed_at"])).dropna(subset=["_t"]).sort_values("_t", kind="stable")
        # nycflights13 has a few impossible wind readings (over 900 knots); cap them at 100 knots.
        wind = w["wind_kt"].clip(upper=100.0)
        w = w.assign(wind_kt=wind, gust_kt=w["gust_kt"].fillna(wind).clip(upper=100.0))
        for code, g in w.groupby("station"):
            self._by_station[str(code)] = (g["_t"].to_numpy(), g[list(WX_FIELDS)].to_numpy(dtype=float))

    def at(self, codes: np.ndarray, t: np.ndarray) -> dict[str, np.ndarray]:
        n = len(t)
        values = np.full((n, len(WX_FIELDS)), np.nan)
        age = np.full(n, np.nan)
        codes_s = pd.Series(codes, dtype=object)
        for code, idx in codes_s.groupby(codes_s).groups.items():
            if code not in self._by_station:
                continue
            idx = np.asarray(idx)
            obs_t, obs = self._by_station[code]
            pos = np.searchsorted(obs_t, t[idx], side="right") - 1
            ok = pos >= 0
            values[idx[ok]] = obs[pos[ok]]
            age[idx[ok]] = t[idx[ok]] - obs_t[pos[ok]]
        missing = ~np.isfinite(age) | (age > WX_STALE_MIN)
        out = {name: values[:, i] for i, name in enumerate(WX_FIELDS)}
        out["wx_age_min"] = np.where(np.isfinite(age), age, WX_STALE_MIN)
        out["wx_missing"] = missing.astype(float)
        return out


@dataclass
class AirportHourTable:
    """Airport state at the start of every hour, for the airport-hour graph nodes and the GRU sequences."""

    airports: list[str]
    start_min: float
    hours: int
    values: np.ndarray  # [airports, hours, len(AIRPORT_NUMERIC)]

    def flat_index(self, codes: np.ndarray, hour_min: np.ndarray) -> np.ndarray:
        pos = {a: i for i, a in enumerate(self.airports)}
        a_idx = np.array([pos.get(c, -1) for c in codes], dtype=np.int64)
        h_idx = np.round((hour_min - self.start_min) / 60).astype(np.int64)
        ok = (a_idx >= 0) & (h_idx >= 0) & (h_idx < self.hours)
        return np.where(ok, a_idx * self.hours + h_idx, -1)

    def window(self, start_min: float, end_min: float) -> AirportHourTable:
        """The hours in [start, end], e.g. only the training months when fitting normalisation statistics."""
        lo = int(np.clip(np.floor((start_min - self.start_min) / 60), 0, self.hours))
        hi = int(np.clip(np.floor((end_min - self.start_min) / 60) + 1, lo, self.hours))
        return AirportHourTable(self.airports, self.start_min + 60 * lo, hi - lo, self.values[:, lo:hi])

    def sequences(self, flat: np.ndarray, length: int) -> np.ndarray:
        """[n, length, F] of the hours ending at each flat index (oldest first); hours before the table are zero."""
        feats = self.values.reshape(-1, self.values.shape[-1])
        out = np.zeros((len(flat), length, feats.shape[1]), dtype=np.float32)
        for step in range(length):
            back = length - 1 - step
            src = flat - back
            same_airport = (flat >= 0) & (src // self.hours == flat // self.hours) & (src >= 0)
            out[same_airport, step] = feats[src[same_airport]]
        return out


@dataclass
class FeatureEncoder:
    """Turns legs and weather into feature rows, graph matrices and HGB tables with one shared definition."""

    carriers: list[str] = field(default_factory=list)
    origins: list[str] = field(default_factory=list)
    mean: dict[str, float] = field(default_factory=dict)
    std: dict[str, float] = field(default_factory=dict)
    ah_mean: list[float] = field(default_factory=list)
    ah_std: list[float] = field(default_factory=list)
    min_turn: float = MIN_TURN_MIN

    # ---- rows -------------------------------------------------------------------------------------------
    def leg_features(
        self,
        legs: pd.DataFrame,
        weather: pd.DataFrame | None = None,
        horizons: tuple[int, ...] = HORIZONS,
        targets: list[str] | None = None,
        as_of: pd.Timestamp | str | None = None,
    ) -> pd.DataFrame:
        """One row per (target leg, horizon): META columns plus LEG_NUMERIC, all known at T = sched_dep - h, or at
        `as_of` when that is earlier. Training leaves `as_of` out: every T is in the past there."""
        df = normalise_legs(legs).sort_values(["sched_dep", "leg_id"], kind="stable").reset_index(drop=True)
        n = len(df)
        sched_dep, sched_arr = to_minutes(df["sched_dep"]), to_minutes(df["sched_arr"])
        act_dep, act_arr = to_minutes(df["act_dep"]), to_minutes(df["act_arr"])
        dep_delay = df["dep_delay"].to_numpy(dtype=float)
        arr_delay = df["arr_delay"].to_numpy(dtype=float)
        origin = df["origin"].to_numpy(dtype=object)
        dest = df["dest"].to_numpy(dtype=object)
        block = sched_arr - sched_dep

        prev = self._previous_same_tail(df, sched_dep)
        has_prev = prev >= 0
        p = np.where(has_prev, prev, 0)
        gap = np.where(has_prev, sched_dep - sched_arr[p], np.nan)
        connects = has_prev & (dest[p] == origin)
        # Only NYC departures exist in nycflights13, so the inbound leg is usually missing: assume it mirrors the
        # outbound's scheduled block time and needs two minimum turns.
        slack = np.where(connects, gap - self.min_turn, gap - block[p] - 2 * self.min_turn)
        peers = self._schedule_peers(origin, sched_dep)
        cal = calendar(sched_dep, origin)
        airport_index = AirportIndex(origin, sched_dep, act_dep, dep_delay)
        weather_index = WeatherIndex(normalise_weather(weather))

        rows = np.arange(n) if targets is None else np.flatnonzero(df["leg_id"].isin(list(targets)).to_numpy())
        latest = np.inf if as_of is None else float(to_minutes(pd.Series([pd.Timestamp(as_of)]))[0])
        frames = []
        for h in horizons:
            r = rows
            t = np.minimum(sched_dep[r] - h, latest)
            pr, hp = p[r], has_prev[r]
            dep_known = hp & (act_dep[pr] <= t)
            arr_known = hp & (act_arr[pr] <= t)
            dep_lb = np.where(hp & ~dep_known, np.maximum(t - sched_dep[pr], 0.0), 0.0)
            arr_lb = np.where(hp & ~arr_known, np.maximum(t - sched_arr[pr], 0.0), 0.0)
            prev_dep = np.where(dep_known, dep_delay[pr], 0.0)
            prev_arr = np.where(arr_known, arr_delay[pr], 0.0)
            arr_est = np.where(
                arr_known, prev_arr, np.where(dep_known, np.maximum(prev_dep, arr_lb), np.maximum(dep_lb, arr_lb))
            )
            slack_r = slack[r]
            prop = np.where(hp, np.maximum(arr_est - np.nan_to_num(slack_r, nan=1e9), 0.0), 0.0)
            ap = airport_index.state(origin[r], t)
            wx = weather_index.at(origin[r], t)
            gap_r = np.clip(np.nan_to_num(gap[r], nan=2880.0), -60.0, 2880.0)
            frame = pd.DataFrame(
                {
                    "leg_id": df["leg_id"].to_numpy()[r],
                    "horizon_min": np.full(len(r), h, dtype=np.int64),
                    "t_min": t,
                    "sched_dep_min": sched_dep[r],
                    "origin": origin[r],
                    "dest": dest[r],
                    "tail_no": df["tail_no"].to_numpy(dtype=object)[r],
                    "carrier": df["carrier"].to_numpy(dtype=object)[r],
                    "service_date": df["service_date"].to_numpy(dtype=object)[r],
                    "prev_leg_id": np.where(hp, df["leg_id"].to_numpy(dtype=object)[pr], None),
                    "y": np.where(np.isfinite(act_dep[r]), dep_delay[r], np.nan),
                    "horizon_h": np.full(len(r), h / 60.0),
                    "block_min": block[r],
                    "sched_peers": peers[r],
                    "prev_exists": hp.astype(float),
                    "prev_connects": connects[r].astype(float),
                    "turn_gap_min": gap_r,
                    "turn_slack_min": np.clip(np.nan_to_num(slack_r, nan=2880.0), -600.0, 2880.0),
                    "prev_dep_known": dep_known.astype(float),
                    "prev_dep_delay": prev_dep,
                    "prev_dep_lb": dep_lb,
                    "prev_arr_known": arr_known.astype(float),
                    "prev_arr_delay": prev_arr,
                    "prev_arr_est": arr_est,
                    "prop_point": prop,
                    "origin_recent_mean": ap["recent_mean"],
                    "origin_recent_count": ap["recent_count"],
                    "origin_backlog": ap["backlog"],
                    **{k: wx[k] for k in (*WX_FIELDS, "wx_age_min", "wx_missing")},
                    **{k: v[r] for k, v in cal.items()},
                }
            )
            frames.append(frame)
        return pd.concat(frames, ignore_index=True)

    @staticmethod
    def _previous_same_tail(df: pd.DataFrame, sched_dep: np.ndarray) -> np.ndarray:
        prev = np.full(len(df), -1, dtype=np.int64)
        tails = df["tail_no"]
        valid = tails.notna().to_numpy()
        if not valid.any():
            return prev
        idx = np.flatnonzero(valid)
        order = idx[np.lexsort((sched_dep[idx], tails.to_numpy(dtype=object)[idx].astype(str)))]
        ordered_tails = tails.to_numpy(dtype=object)[order]
        same = np.concatenate([[False], ordered_tails[1:] == ordered_tails[:-1]])
        prev[order[1:][same[1:]]] = order[:-1][same[1:]]
        return prev

    @staticmethod
    def _schedule_peers(origin: np.ndarray, sched_dep: np.ndarray) -> np.ndarray:
        out = np.zeros(len(origin))
        codes = pd.Series(origin, dtype=object)
        for _, idx in codes.groupby(codes).groups.items():
            idx = np.asarray(idx)
            s = np.sort(sched_dep[idx])
            hi = np.searchsorted(s, sched_dep[idx] + PEER_WINDOW_MIN, side="right")
            lo = np.searchsorted(s, sched_dep[idx] - PEER_WINDOW_MIN, side="left")
            out[idx] = hi - lo - 1
        return out

    # ---- airport-hour table -------------------------------------------------------------------------------
    def airport_hours(
        self,
        legs: pd.DataFrame,
        weather: pd.DataFrame | None,
        start_min: float,
        end_min: float,
        airport_codes: list[str] | None = None,
    ) -> AirportHourTable:
        """Airport state at the top of every hour in [start, end], computed with the same rules as leg rows."""
        df = normalise_legs(legs)
        codes = sorted(set(df["origin"].dropna().astype(str))) if airport_codes is None else list(airport_codes)
        start = np.floor(start_min / 60) * 60
        hours = int(max(np.floor(end_min / 60) * 60 - start, 0) // 60) + 1
        hour_t = start + 60 * np.arange(hours)
        ap_index = AirportIndex(
            df["origin"].to_numpy(dtype=object),
            to_minutes(df["sched_dep"]),
            to_minutes(df["act_dep"]),
            df["dep_delay"].to_numpy(dtype=float),
        )
        wx_index = WeatherIndex(normalise_weather(weather))
        values = np.zeros((len(codes), hours, len(AIRPORT_NUMERIC)), dtype=np.float32)
        for i, code in enumerate(codes):
            code_arr = np.full(hours, code, dtype=object)
            ap = ap_index.state(code_arr, hour_t)
            wx = wx_index.at(code_arr, hour_t)
            cal = calendar(hour_t, code_arr)
            cols = {**ap, **wx, **cal}
            values[i] = np.stack([np.nan_to_num(cols[name], nan=0.0) for name in AIRPORT_NUMERIC], axis=1)
        return AirportHourTable(codes, float(start), hours, values)

    # ---- fitting and matrices -----------------------------------------------------------------------------
    def fit(
        self, frame: pd.DataFrame, table: AirportHourTable | None = None, max_categories: int = 30
    ) -> FeatureEncoder:
        self.carriers = list(frame["carrier"].astype(str).value_counts().index[:max_categories])
        self.origins = list(frame["origin"].astype(str).value_counts().index[:max_categories])
        for col in LEG_NUMERIC:
            v = frame[col].to_numpy(dtype=float)
            m = float(np.nanmean(v)) if np.isfinite(v).any() else 0.0
            s = float(np.nanstd(v)) if np.isfinite(v).any() else 1.0
            self.mean[col], self.std[col] = m, (s if s > 1e-9 else 1.0)
        if table is not None:
            flat = table.values.reshape(-1, table.values.shape[-1]).astype(float)
            self.ah_mean = flat.mean(axis=0).tolist()
            sd = flat.std(axis=0)
            self.ah_std = np.where(sd > 1e-9, sd, 1.0).tolist()
        return self

    def feature_names(self) -> list[str]:
        return [
            *LEG_NUMERIC,
            *(f"carrier={c}" for c in self.carriers),
            "carrier=other",
            *(f"origin={o}" for o in self.origins),
            "origin=other",
        ]

    def _one_hot(self, values: pd.Series, levels: list[str]) -> np.ndarray:
        pos = {v: i for i, v in enumerate(levels)}
        idx = np.array([pos.get(str(v), len(levels)) for v in values], dtype=np.int64)
        out = np.zeros((len(values), len(levels) + 1), dtype=np.float32)
        out[np.arange(len(values)), idx] = 1.0
        return out

    def tabular(self, frame: pd.DataFrame) -> np.ndarray:
        """Raw features (missing kept as NaN) for the gradient-boosting baseline."""
        num = frame[LEG_NUMERIC].to_numpy(dtype=np.float32)
        return np.hstack(
            [num, self._one_hot(frame["carrier"], self.carriers), self._one_hot(frame["origin"], self.origins)]
        )

    def matrix(self, frame: pd.DataFrame) -> np.ndarray:
        """Standardised features with missing values at the training mean, for the graph network."""
        if not self.mean:
            raise RuntimeError("FeatureEncoder.fit must run before matrix")
        num = frame[LEG_NUMERIC].to_numpy(dtype=float)
        mean = np.array([self.mean[c] for c in LEG_NUMERIC])
        std = np.array([self.std[c] for c in LEG_NUMERIC])
        z = np.nan_to_num((num - mean) / std, nan=0.0)
        z = np.clip(z, -10, 10).astype(np.float32)
        return np.hstack(
            [z, self._one_hot(frame["carrier"], self.carriers), self._one_hot(frame["origin"], self.origins)]
        )

    def airport_matrix(self, seq: np.ndarray) -> np.ndarray:
        if not self.ah_mean:
            return seq.astype(np.float32)
        z = (seq - np.array(self.ah_mean, dtype=np.float32)) / np.array(self.ah_std, dtype=np.float32)
        return np.clip(z, -10, 10).astype(np.float32)

    def to_dict(self) -> dict:
        return {
            "carriers": self.carriers,
            "origins": self.origins,
            "mean": self.mean,
            "std": self.std,
            "ah_mean": self.ah_mean,
            "ah_std": self.ah_std,
            "min_turn": self.min_turn,
        }

    @classmethod
    def from_dict(cls, d: dict) -> FeatureEncoder:
        return cls(**d)
