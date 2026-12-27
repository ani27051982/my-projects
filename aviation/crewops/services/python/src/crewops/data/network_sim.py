"""A seeded synthetic multi-hub airline: schedule, weather shocks, delays and stand-in forecasts.

Three hubs and about twenty spokes from real US airports (airportsdata), around sixty tails flying
three to six legs a day as hub-and-spoke rotations, block times from great-circle distance. Delays
come from airport-hour weather shocks (one shared draw per airport and hour, so legs there move
together), per-leg noise, and propagation along each tail's rotation through turn slack.

Legs come out in LEG_COLUMNS with planned and actual times, so the risk engine, the solver and
the replay feed run the same code on simulated and real days.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from crewops.data import airports
from crewops.data.schema import LEG_COLUMNS, WEATHER_COLUMNS

HUBS = ("ATL", "ORD", "DFW")
SPOKES = (
    "BOS",
    "LGA",
    "DCA",
    "PHL",
    "MIA",
    "MCO",
    "TPA",
    "CLT",
    "DTW",
    "MSP",
    "STL",
    "MCI",
    "DEN",
    "PHX",
    "LAS",
    "IAH",
    "MSY",
    "BNA",
    "RDU",
    "PIT",
    "CLE",
    "IND",
)
CARRIER = "CX"
MAX_LEG_KM = 2500.0
HUB_TURN = (50, 80)
SPOKE_TURN = (40, 60)
MIN_TURN_HUB = 45
MIN_TURN_SPOKE = 35
LAYOVER = timedelta(hours=13)
HORIZONS = (120, 240, 360)
FORECAST_SIGMA = {120: 0.2, 240: 0.35, 360: 0.5}

# Delay generator parameters (minutes). The stand-in forecaster knows these distributions but not the draws.
NOISE_SHIFT = -5.0
NOISE_SHAPE, NOISE_SCALE = 1.2, 9.0
SHARED_SHAPE = 4.0  # gamma shape of the airport-hour shared factor (mean 1)
LEG_SHAPE = 6.0  # gamma shape of the per-leg factor (mean 1)
AIRBORNE_SD = 4.0
HOLDING_SHARE = 0.35  # share of the destination airport-hour shock added as holding


def great_circle_km(a: str, b: str) -> float:
    ia, ib = airports.info(a), airports.info(b)
    lat1, lon1, lat2, lon2 = map(math.radians, (ia["lat"], ia["lon"], ib["lat"], ib["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def block_minutes(a: str, b: str) -> int:
    """Taxi allowance plus cruise at 780 km/h, rounded to 5 minutes."""
    return int(5 * round((20 + great_circle_km(a, b) / 780.0 * 60) / 5))


def min_turn(airport: str) -> int:
    return MIN_TURN_HUB if airport in HUBS else MIN_TURN_SPOKE


@dataclass(frozen=True)
class Storm:
    """A forced thunderstorm: local start hour, length in hours and peak shock in minutes."""

    airport: str
    start_local_hour: int
    hours: int
    peak: float


@dataclass(frozen=True)
class NetworkConfig:
    seed: int = 7
    start: date = date(2026, 6, 1)
    days: int = 3
    n_tails: int = 72
    hubs: tuple[str, ...] = HUBS
    spokes: tuple[str, ...] = SPOKES
    hub_weights: tuple[float, ...] = (0.4, 0.3, 0.3)
    legs_per_day: tuple[int, ...] = (3, 4, 5, 6)
    legs_weights: tuple[float, ...] = (0.1, 0.2, 0.25, 0.45)
    hub_to_hub_share: float = 0.1
    storm_prob_hub: float = 0.14
    storm_prob_spoke: float = 0.10


@dataclass
class Network:
    config: NetworkConfig
    legs: pd.DataFrame  # planned legs in LEG_COLUMNS (actual times empty)
    tails: pd.DataFrame  # tail_no, hub

    def day(self, index: int) -> date:
        return self.config.start + timedelta(days=index)

    def legs_on(self, index: int) -> pd.DataFrame:
        day = self.day(index)
        return self.legs[self.legs["service_date"] == day].reset_index(drop=True)


def _rng(seed: int, *parts: int) -> np.random.Generator:
    return np.random.default_rng([seed, *parts])


def _round5(minutes: float) -> int:
    return int(5 * round(minutes / 5))


# Schedule ---------------------------------------------------------------------------------------
def build_network(config: NetworkConfig | None = None) -> Network:
    """Build the planned schedule for config.days consecutive days."""
    config = config or NetworkConfig()
    rng = _rng(config.seed, 0)
    reach = {h: [s for s in config.spokes if great_circle_km(h, s) <= MAX_LEG_KM] for h in config.hubs}
    rows: list[dict] = []
    tails = []
    weights = np.array(config.hub_weights) / sum(config.hub_weights)
    lw = np.array(config.legs_weights) / sum(config.legs_weights)
    for t in range(config.n_tails):
        hub = config.hubs[int(rng.choice(len(config.hubs), p=weights))]
        tail_no = f"N{100 + t}CX"
        tails.append({"tail_no": tail_no, "hub": hub})
        pos, prev_arr = hub, None
        for d in range(config.days):
            day = config.start + timedelta(days=d)
            target = int(rng.choice(config.legs_per_day, p=lw))
            t0 = datetime.combine(day, time(6, 0), airports.tz(pos)) + timedelta(minutes=5 * int(rng.integers(0, 37)))
            if prev_arr is not None and pos != hub:
                t0 = max(t0, prev_arr + LAYOVER)
            legs = _tail_day(rng, config, hub, pos, t0, day, target, reach[hub])
            for k, (o, dst, dep, arr) in enumerate(legs):
                flight_no = f"{CARRIER}{1000 + t * 8 + k}"
                dep_u, arr_u = pd.Timestamp(dep).tz_convert("UTC"), pd.Timestamp(arr).tz_convert("UTC")
                rows.append(
                    {
                        "leg_id": f"{flight_no}-{o}-{dep_u:%Y%m%dT%H%M}",
                        "tail_no": tail_no,
                        "flight_no": flight_no,
                        "carrier": CARRIER,
                        "origin": o,
                        "dest": dst,
                        "sched_dep": dep_u,
                        "sched_arr": arr_u,
                        "service_date": day,
                    }
                )
            if legs:
                pos, prev_arr = legs[-1][1], legs[-1][3]
    frame = pd.DataFrame(rows)
    for col in ("act_dep", "act_arr"):
        frame[col] = pd.Series(pd.NaT, index=frame.index, dtype="datetime64[ns, UTC]")
    frame["dep_delay"] = np.nan
    frame["arr_delay"] = np.nan
    frame = frame[LEG_COLUMNS].sort_values(["sched_dep", "leg_id"]).reset_index(drop=True)
    return Network(config, frame, pd.DataFrame(tails))


def _tail_day(
    rng: np.random.Generator,
    config: NetworkConfig,
    hub: str,
    pos: str,
    t: datetime,
    day: date,
    target: int,
    reach: list[str],
) -> list[tuple[str, str, datetime, datetime]]:
    legs: list[tuple[str, str, datetime, datetime]] = []
    hub_tz = airports.tz(hub)
    day_end = datetime.combine(day, time(23, 0), hub_tz)

    def fly(o: str, dst: str, dep: datetime) -> datetime:
        arr = dep + timedelta(minutes=block_minutes(o, dst))
        legs.append((o, dst, dep, arr))
        lo, hi = HUB_TURN if dst in HUBS else SPOKE_TURN
        return arr + timedelta(minutes=_round5(rng.uniform(lo, hi)))

    if pos != hub:
        t = fly(pos, hub, t)
    while len(legs) < target:
        others = [h for h in config.hubs if h != hub and great_circle_km(h, hub) <= MAX_LEG_KM]
        pool = others if (others and rng.random() < config.hub_to_hub_share) else reach
        remaining = target - len(legs)
        fits = []
        for dst in pool:
            out_arr = t + timedelta(minutes=block_minutes(hub, dst))
            if remaining >= 2:
                back = out_arr + timedelta(minutes=SPOKE_TURN[1] + block_minutes(dst, hub))
                ok = back <= day_end
            else:
                ok = out_arr.astimezone(airports.tz(dst)).time() <= time(21, 0) and dst not in config.hubs
            if ok:
                fits.append(dst)
        if not fits:
            break
        dst = fits[int(rng.integers(len(fits)))]
        t = fly(hub, dst, t)
        if remaining >= 2:
            t = fly(dst, hub, t)
    return legs


# Rotations and propagation ----------------------------------------------------------------------
class Rotations:
    """Each tail's legs in time order, the turn slack before every leg, and vectorised propagation."""

    def __init__(
        self,
        tail: np.ndarray,
        sched_dep_s: np.ndarray,
        sched_arr_s: np.ndarray,
        origin: np.ndarray,
        turn: Callable[[str], int] = min_turn,
    ) -> None:
        n = len(tail)
        order = np.lexsort((sched_dep_s, tail))
        self.prev = np.full(n, -1, dtype=np.int64)
        self.depth = np.zeros(n, dtype=np.int64)
        for a, b in zip(order[:-1], order[1:], strict=False):
            if tail[a] == tail[b]:
                self.prev[b] = a
                self.depth[b] = self.depth[a] + 1
        gap_min = np.where(self.prev >= 0, (sched_dep_s - sched_arr_s[np.maximum(self.prev, 0)]) / 60.0, np.inf)
        turns = np.array([turn(str(o)) for o in origin], dtype=float) if n else np.zeros(0)
        self.slack = np.maximum(gap_min - turns, 0.0)
        self.levels = [np.flatnonzero(self.depth == k) for k in range(int(self.depth.max()) + 1 if n else 0)]

    @classmethod
    def from_frame(cls, legs: pd.DataFrame) -> Rotations:
        return cls(
            legs["tail_no"].to_numpy(),
            _seconds(legs["sched_dep"]),
            _seconds(legs["sched_arr"]),
            legs["origin"].to_numpy(),
        )

    def propagate(self, own_dep: np.ndarray, block_dev: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """own_dep and block_dev are (paths, legs) minutes; returns departure and arrival delays."""
        dep = np.array(own_dep, dtype=float, copy=True)
        arr = np.empty_like(dep)
        for idx in self.levels:
            p = self.prev[idx]
            has = p >= 0
            if has.any():
                j = idx[has]
                dep[:, j] = np.maximum(own_dep[:, j], arr[:, p[has]] - self.slack[j])
            arr[:, idx] = dep[:, idx] + block_dev[:, idx]
        return dep, arr


def _seconds(col: pd.Series) -> np.ndarray:
    """UTC timestamps as float seconds since the epoch."""
    return pd.to_datetime(col, utc=True).dt.as_unit("ns").astype("int64").to_numpy() / 1e9


# Weather ----------------------------------------------------------------------------------------
def weather_day(network: Network, index: int, storms: Iterable[Storm] = ()) -> pd.DataFrame:
    """Airport-hour shocks for one day: airport, hour (UTC), intensity (minutes) and the shared factor."""
    cfg = network.config
    rng = _rng(cfg.seed, 1, index)
    day = network.day(index)
    first = pd.Timestamp(datetime.combine(day, time(6, 0)), tz="UTC")
    hours = pd.date_range(first, periods=30, freq="h")
    forced: dict[str, list[Storm]] = {}
    for s in storms:
        forced.setdefault(s.airport, []).append(s)
    rows = []
    for ap in (*cfg.hubs, *cfg.spokes):
        zone = airports.tz(ap)
        local_hours = np.array([h.tz_convert(zone).hour for h in hours])
        local_days = [h.tz_convert(zone).date() for h in hours]
        intensity = 3.0 + rng.gamma(1.0, 2.0, size=len(hours))
        events = list(forced.get(ap, []))
        p = cfg.storm_prob_hub if ap in cfg.hubs else cfg.storm_prob_spoke
        if rng.random() < p:
            events.append(Storm(ap, int(rng.integers(12, 20)), int(rng.integers(1, 5)), float(rng.gamma(3.0, 20.0))))
        for ev in events:
            for k in range(ev.hours):
                shape = 1.0 if 0 < k < ev.hours - 1 or ev.hours <= 2 else 0.6
                hit = (local_hours == (ev.start_local_hour + k) % 24) & np.array([d == day for d in local_days])
                intensity = np.where(hit, intensity + ev.peak * shape, intensity)
        shared = rng.gamma(SHARED_SHAPE, 1.0 / SHARED_SHAPE, size=len(hours))
        rows.append(pd.DataFrame({"airport": ap, "hour": hours, "intensity": intensity, "shared": shared}))
    return pd.concat(rows, ignore_index=True)


def _lookup(weather: pd.DataFrame, airport: pd.Series, at: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    table = {
        (a, h): (i, s)
        for a, h, i, s in zip(weather["airport"], weather["hour"], weather["intensity"], weather["shared"], strict=True)
    }
    hours = pd.to_datetime(at, utc=True).dt.floor("h")
    out = [table.get((a, h), (3.0, 1.0)) for a, h in zip(airport, hours, strict=True)]
    arr = np.array(out, dtype=float).reshape(-1, 2)
    return arr[:, 0], arr[:, 1]


def observations(weather: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    """METAR-like hourly observations (WEATHER_COLUMNS) consistent with the shocks; station is ICAO."""
    rng = np.random.default_rng(seed)
    n = len(weather)
    storm = weather["intensity"].to_numpy() > 20
    icao = weather["airport"].map(lambda a: airports.info(a)["icao"])
    wind = np.round(rng.uniform(4, 12, n) + storm * rng.uniform(8, 18, n))
    gust = np.where(storm, wind + np.round(rng.uniform(8, 20, n)), np.nan)
    vis = np.where(storm, np.round(rng.uniform(0.5, 4.0, n), 1), 10.0)
    precip = np.where(storm, np.round(rng.uniform(0.1, 0.8, n), 2), 0.0)
    temp = np.round(24 + rng.normal(0, 4, n) - storm * 3, 1)
    frame = pd.DataFrame(
        {
            "station": icao,
            "observed_at": weather["hour"] + pd.Timedelta(minutes=51),
            "temp_c": temp,
            "wind_kt": wind,
            "gust_kt": gust,
            "visibility_mi": vis,
            "precip_in": precip,
        }
    )
    return frame[WEATHER_COLUMNS].sort_values(["observed_at", "station"]).reset_index(drop=True)


# Delays -----------------------------------------------------------------------------------------
def own_delays(legs: pd.DataFrame, weather: pd.DataFrame, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """One draw of each leg's own departure delay and its airborne deviation (minutes)."""
    n = len(legs)
    i_o, g_o = _lookup(weather, legs["origin"], legs["sched_dep"])
    i_d, g_d = _lookup(weather, legs["dest"], legs["sched_arr"])
    noise = NOISE_SHIFT + rng.gamma(NOISE_SHAPE, NOISE_SCALE, n)
    own = noise + i_o * g_o * rng.gamma(LEG_SHAPE, 1.0 / LEG_SHAPE, n)
    airborne = rng.normal(0, AIRBORNE_SD, n) + HOLDING_SHARE * i_d * g_d * rng.gamma(LEG_SHAPE, 1.0 / LEG_SHAPE, n)
    return own, np.maximum(airborne, -10.0)


def simulate_delays(legs: pd.DataFrame, weather: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Fill act_dep, act_arr, dep_delay and arr_delay (whole minutes) for one day's legs."""
    rng = np.random.default_rng(seed)
    own, airborne = own_delays(legs, weather, rng)
    rot = Rotations.from_frame(legs)
    dep, arr = rot.propagate(own[None, :], airborne[None, :])
    out = legs.copy()
    out["dep_delay"] = np.round(dep[0])
    out["arr_delay"] = np.round(arr[0])
    out["act_dep"] = out["sched_dep"] + pd.to_timedelta(out["dep_delay"], unit="m")
    out["act_arr"] = out["sched_arr"] + pd.to_timedelta(out["arr_delay"], unit="m")
    return out


def forecast_quantiles(
    legs: pd.DataFrame, weather: pd.DataFrame, seed: int, horizons: Iterable[int] = HORIZONS, draws: int = 400
) -> pd.DataFrame:
    """Stand-in for the delay GNN: quantiles of each leg's own departure delay.

    It knows the generator's shock distributions and sees the airport-hour intensity through a
    multiplicative error that grows with the horizon (shared within an airport-hour), but not the
    shared factor, the per-leg factor or the noise drawn for the day. It does not forecast holding.
    """
    rng = np.random.default_rng(seed)
    i_o, _ = _lookup(weather, legs["origin"], legs["sched_dep"])
    keys = legs["origin"].astype(str) + pd.to_datetime(legs["sched_dep"], utc=True).dt.floor("h").astype(str)
    codes, uniq = pd.factorize(keys)
    n = len(legs)
    rows = []
    for h in horizons:
        sigma = FORECAST_SIGMA.get(h, 0.5)
        err = np.exp(rng.normal(0, sigma, len(uniq)) - sigma**2 / 2)[codes] if n else np.zeros(0)
        seen = i_o * err
        noise = NOISE_SHIFT + rng.gamma(NOISE_SHAPE, NOISE_SCALE, (n, draws))
        g = rng.gamma(SHARED_SHAPE, 1.0 / SHARED_SHAPE, (n, draws))
        f = rng.gamma(LEG_SHAPE, 1.0 / LEG_SHAPE, (n, draws))
        x = noise + seen[:, None] * g * f
        q = np.quantile(x, [0.1, 0.5, 0.9], axis=1) if n else np.zeros((3, 0))
        rows.append(
            pd.DataFrame(
                {
                    "leg_id": legs["leg_id"].to_numpy(),
                    "horizon_min": h,
                    "p10": np.round(q[0], 1),
                    "p50": np.round(q[1], 1),
                    "p90": np.round(q[2], 1),
                }
            )
        )
    return pd.concat(rows, ignore_index=True)


def forecast_payload(
    quantiles: pd.DataFrame,
    run_id: str,
    model_version: str = "sim-standin-1",
    baseline: bool = False,
    as_of: pd.Timestamp | datetime | None = None,
) -> dict:
    """A delay.forecast.v1 payload without event_id; `as_of`, when given, is the time it was made for (occurred_at)."""
    items = [
        {
            "leg_id": str(r.leg_id),
            "horizon_min": int(r.horizon_min),
            "p10": float(r.p10),
            "p50": float(r.p50),
            "p90": float(r.p90),
        }
        for r in quantiles.itertuples(index=False)
    ]
    out = {"run_id": run_id, "model_version": model_version, "baseline": baseline, "forecasts": items}
    return out if as_of is None else {**out, "occurred_at": as_of.isoformat()}


@dataclass
class SimulatedDay:
    index: int
    planned: pd.DataFrame
    actual: pd.DataFrame
    weather: pd.DataFrame
    forecasts: pd.DataFrame
    storms: tuple[Storm, ...] = field(default_factory=tuple)

    @property
    def service_date(self) -> date:
        return self.planned["service_date"].iloc[0]


def simulate_day(network: Network, index: int, storms: Iterable[Storm] = ()) -> SimulatedDay:
    storms = tuple(storms)
    planned = network.legs_on(index)
    weather = weather_day(network, index, storms)
    actual = simulate_delays(planned, weather, seed=network.config.seed * 1000 + index)
    forecasts = forecast_quantiles(planned, weather, seed=network.config.seed * 1000 + index + 500_000)
    return SimulatedDay(index, planned, actual, weather, forecasts, storms)
