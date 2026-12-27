"""The risk engine: delay forecasts in, each crew's chance of a duty breach or missed connection out.

PathSampler draws 2,000 own-delay paths per leg from the forecast quantiles with a shared shock per
airport-hour; Rotations pushes them along each tail through turn slack; BreachScorer checks every
crew's duty on every path. The deterministic baseline does the same with p50 only (one path, so
probabilities are 0 or 1), which is the propagation baseline the design compares against.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
import pandas as pd

from crewops.common.rules import Duty
from crewops.data.crews import CrewWorld
from crewops.data.network_sim import Rotations
from crewops.risk.cluster import assign_clusters
from crewops.risk.sampler import PathSampler
from crewops.risk.scorer import MIN_CREW_CONNECT, BreachScorer, DutySpec, LegTable, make_spec

FALLBACK_QUANTILES = (-5.0, 2.0, 25.0)
DUTY_BREACH = "DUTY_BREACH"
MISSED_CONNECTION = "MISSED_CONNECTION"


@dataclass
class DelayPaths:
    table: LegTable
    dep: np.ndarray
    arr: np.ndarray

    @property
    def n(self) -> int:
        return int(self.dep.shape[0])


@dataclass
class CrewRisk:
    crew_id: str
    pairing_id: str
    base: str
    leg_ids: tuple[str, ...]
    p_breach: float
    p_missed: float
    code_probs: dict[str, float]
    critical_leg: str


@dataclass
class RiskRun:
    run_id: str
    generated_at: str
    day: date
    threshold: float
    crews: list[CrewRisk]
    items: list[dict[str, Any]]
    clusters: dict[str, list[str]]
    paths: DelayPaths
    elapsed_s: float
    quantiles: tuple[np.ndarray, np.ndarray, np.ndarray] = field(default=(np.zeros(0),) * 3)
    run_time_s: float | None = None

    def board(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "generated_at": self.generated_at,
            "threshold": self.threshold,
            "items": self.items,
        }


def quantile_frame(forecast: dict[str, Any] | pd.DataFrame) -> pd.DataFrame:
    if isinstance(forecast, pd.DataFrame):
        return forecast
    return pd.DataFrame(forecast.get("forecasts", []), columns=["leg_id", "horizon_min", "p10", "p50", "p90"])


def forecast_time_s(forecast: dict[str, Any]) -> float:
    """When the forecast was made for, in seconds since the epoch: its occurred_at, which the delay-forecaster sets
    to the snapshot's as_of. On a replayed day that is the simulated time, not the wall clock."""
    value = forecast.get("occurred_at")
    if not value:
        raise ValueError("the forecast has no occurred_at, the time it was made for")
    stamp = pd.Timestamp(value)
    return (stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp).timestamp()


def pick_quantiles(q: pd.DataFrame, table: LegTable, run_time_s: float | None) -> tuple[np.ndarray, ...]:
    """For each leg, the smallest horizon that covers its departure (or the longest one available)."""
    n = len(table)
    out = np.tile(np.array(FALLBACK_QUANTILES, dtype=float)[:, None], (1, n))
    if q.empty:
        return out[0], out[1], out[2]
    q = q[q["leg_id"].isin(table.index)]
    by_leg: dict[str, list[tuple[int, float, float, float]]] = {}
    for r in q.itertuples(index=False):
        by_leg.setdefault(str(r.leg_id), []).append((int(r.horizon_min), float(r.p10), float(r.p50), float(r.p90)))
    for leg_id, rows in by_leg.items():
        i = table.index[leg_id]
        rows.sort()
        lead = (table.sched_dep[i] - run_time_s) / 60.0 if run_time_s is not None else np.inf
        chosen = next((r for r in rows if r[0] >= lead), rows[-1])
        out[:, i] = chosen[1:]
    return out[0], out[1], out[2]


def airport_hour_groups(table: LegTable) -> np.ndarray:
    hours = np.floor(table.sched_dep / 3600.0).astype(np.int64)
    keys = pd.Series(table.origin).astype(str) + ":" + pd.Series(hours).astype(str)
    codes, _ = pd.factorize(keys)
    return codes.astype(np.int64)


class RiskEngine:
    def __init__(
        self,
        world: CrewWorld,
        paths: int = 2000,
        rho: float = 0.5,
        threshold: float = 0.3,
        block_sd: float = 5.0,
        min_connect: float = MIN_CREW_CONNECT,
        cluster_window_h: int = 3,
    ) -> None:
        self.world = world
        self.rules = world.rules
        self.n_paths = paths
        self.rho = rho
        self.threshold = threshold
        self.block_sd = block_sd
        self.min_connect = min_connect
        self.cluster_window_h = cluster_window_h
        self._legs: dict[date, pd.DataFrame] = {}
        self._tables: dict[date, LegTable] = {}
        self._rot: dict[date, Rotations] = {}
        self._specs: dict[date, list[DutySpec]] = {}

    # Inputs --------------------------------------------------------------------------------------
    def legs_for(self, day: date) -> pd.DataFrame:
        if day not in self._legs:
            legs = self.world.legs
            self._legs[day] = legs[legs["service_date"] == day].reset_index(drop=True)
        return self._legs[day]

    def table(self, day: date) -> LegTable:
        if day not in self._tables:
            self._tables[day] = LegTable.from_frame(self.legs_for(day))
        return self._tables[day]

    def rotations(self, day: date) -> Rotations:
        if day not in self._rot:
            self._rot[day] = Rotations.from_frame(self.legs_for(day))
        return self._rot[day]

    def scorer(self, day: date) -> BreachScorer:
        return BreachScorer(self.rules, self.table(day), self.min_connect)

    def crew_context(
        self, crew_id: str, before_leg: str, after_leg: str | None = None
    ) -> tuple[list[Duty], Duty | None]:
        """Planned history up to a duty starting with before_leg, and the next planned duty after it."""
        world = self.world
        start = world.leg_objs[before_leg].dep
        end = world.leg_objs[after_leg or before_leg].dep
        hist = list(world.history.get(crew_id, []))
        nxt = None
        for ref in world.duty_refs(crew_id):
            duty = world.duty(ref.leg_ids, world.pairings[ref.pairing_id].deadhead)
            first = world.leg_objs[ref.leg_ids[0]].dep
            if first < start:
                hist.append(duty)
            elif first > end and nxt is None:
                nxt = duty
        return hist, nxt

    def specs(self, day: date) -> list[DutySpec]:
        if day not in self._specs:
            world = self.world
            table = self.table(day)
            out = []
            for ref in world.duties_on(day):
                pairing = world.pairings[ref.pairing_id]
                legs = [world.leg(x, x in pairing.deadhead) for x in ref.leg_ids]
                hist, nxt = self.crew_context(ref.crew_id, ref.leg_ids[0], ref.leg_ids[-1])
                out.append(
                    make_spec(
                        self.rules, table, ref.crew_id, ref.pairing_id, legs, hist, nxt, world.crews[ref.crew_id].base
                    )
                )
            self._specs[day] = out
        return self._specs[day]

    def day_of(self, forecast: dict[str, Any] | pd.DataFrame) -> date:
        q = quantile_frame(forecast)
        legs = self.world.legs.set_index("leg_id")
        known = q["leg_id"][q["leg_id"].isin(legs.index)]
        if known.empty:
            raise ValueError("forecast names no known leg")
        return legs.loc[known, "service_date"].mode().iloc[0]

    # Paths ---------------------------------------------------------------------------------------
    def sample(
        self,
        day: date,
        forecast: dict[str, Any] | pd.DataFrame,
        run_id: str,
        run_time_s: float | None = None,
        n_paths: int | None = None,
        rho: float | None = None,
    ) -> DelayPaths:
        table = self.table(day)
        p10, p50, p90 = pick_quantiles(quantile_frame(forecast), table, run_time_s)
        sampler = PathSampler(self.rho if rho is None else rho, seed=run_id)
        n = n_paths or self.n_paths
        own = sampler.sample(p10, p50, p90, airport_hour_groups(table), n)
        block = sampler.rng.normal(0.0, self.block_sd, own.shape) if self.block_sd > 0 else np.zeros_like(own)
        dep, arr = self.rotations(day).propagate(own, block)
        return DelayPaths(table, dep, arr)

    def deterministic(
        self, day: date, forecast: dict[str, Any] | pd.DataFrame, run_time_s: float | None = None
    ) -> DelayPaths:
        table = self.table(day)
        _, p50, _ = pick_quantiles(quantile_frame(forecast), table, run_time_s)
        own = p50[None, :]
        dep, arr = self.rotations(day).propagate(own, np.zeros_like(own))
        return DelayPaths(table, dep, arr)

    def from_actual(self, day: date, actual: pd.DataFrame) -> DelayPaths:
        """What happened: actual delays in the table's leg order (one path)."""
        table = self.table(day)
        a = actual.set_index("leg_id").reindex(table.leg_ids)
        dep = a["dep_delay"].to_numpy(dtype=float)[None, :]
        arr = a["arr_delay"].to_numpy(dtype=float)[None, :]
        return DelayPaths(table, np.nan_to_num(dep), np.nan_to_num(arr))

    # Scoring -------------------------------------------------------------------------------------
    def score(self, day: date, paths: DelayPaths) -> list[CrewRisk]:
        scorer = self.scorer(day)
        mean_dep = paths.dep.mean(axis=0)
        out = []
        for spec in self.specs(day):
            res = scorer.evaluate(spec, paths.dep, paths.arr)
            crit = spec.leg_ids[int(np.argmax(mean_dep[spec.idx]))]
            out.append(
                CrewRisk(
                    spec.crew_id,
                    spec.pairing_id,
                    spec.base,
                    spec.leg_ids,
                    float(res.breach.mean()),
                    float(res.missed.mean()),
                    {k: float(v.mean()) for k, v in res.codes.items()},
                    crit,
                )
            )
        return out

    def items(self, run_id: str, day: date, risks: list[CrewRisk]) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
        cluster_of = assign_clusters(risks, self.threshold, self.table(day), self.cluster_window_h, day)
        items = []
        for r in sorted(risks, key=lambda x: x.crew_id):
            for kind, p in ((DUTY_BREACH, r.p_breach), (MISSED_CONNECTION, r.p_missed)):
                if p >= self.threshold and r.crew_id in cluster_of:
                    items.append(
                        {
                            "risk_id": f"{run_id}:{r.crew_id}:{kind}",
                            "crew_id": r.crew_id,
                            "type": kind,
                            "probability": round(min(max(p, 0.0), 1.0), 4),
                            "pairing_id": r.pairing_id,
                            "leg_ids": list(r.leg_ids),
                            "cluster_id": cluster_of[r.crew_id],
                        }
                    )
        clusters: dict[str, list[str]] = {}
        for crew_id, cid in sorted(cluster_of.items()):
            clusters.setdefault(cid, []).append(crew_id)
        return items, clusters

    def run(
        self,
        forecast: dict[str, Any],
        run_id: str | None = None,
        day: date | None = None,
        run_time_s: float | None = None,
    ) -> RiskRun:
        started = time.perf_counter()
        run_id = run_id or str(forecast.get("run_id", "run"))
        day = day or self.day_of(forecast)
        paths = self.sample(day, forecast, run_id, run_time_s)
        risks = self.score(day, paths)
        items, clusters = self.items(run_id, day, risks)
        q = pick_quantiles(quantile_frame(forecast), self.table(day), run_time_s)
        return RiskRun(
            run_id,
            datetime.now(UTC).isoformat(),
            day,
            self.threshold,
            risks,
            items,
            clusters,
            paths,
            time.perf_counter() - started,
            q,
            run_time_s,
        )
