"""Breach scoring over delay paths, vectorised across paths.

A crew reports at its scheduled time, so a late first departure does not move the start of the
flight duty period; FDP runs from scheduled report to the delayed last arrival. Flight time uses
delayed block times. The rule arithmetic below mirrors crewops.common.rules.RuleSet.check exactly
(same windows, same tolerance), and the tests compare the two on sampled paths:

* FDP_MAX and FLIGHT_TIME_MAX: limits from the scheduled report time and segment count.
* MIN_REST: rest before this duty (fixed), and rest between this duty's delayed release and the
  crew's next scheduled report (the next duty breaks MIN_REST).
* Cumulative FDP and flight time: the window ends at the delayed last arrival; an earlier duty (or leg, for flight
  time) counts with the part of it that lies inside.

A missed connection is a change of aircraft inside a duty where the next leg departs before the
delayed arrival plus the minimum crew connection time.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

import numpy as np
import pandas as pd

from crewops.common.rules import HOUR, Duty, Leg, RuleSet, rest_before, shift

EPS = 1e-9
MIN_CREW_CONNECT = 30


@dataclass(frozen=True)
class LegTable:
    """Arrays for one set of legs; times are UTC seconds since the epoch."""

    leg_ids: np.ndarray
    index: dict[str, int]
    sched_dep: np.ndarray
    sched_arr: np.ndarray
    tail: np.ndarray
    origin: np.ndarray
    dest: np.ndarray

    @classmethod
    def from_frame(cls, legs: pd.DataFrame) -> LegTable:
        ids = legs["leg_id"].astype(str).to_numpy()

        def secs(col: str) -> np.ndarray:
            return pd.to_datetime(legs[col], utc=True).dt.as_unit("ns").astype("int64").to_numpy() / 1e9

        return cls(
            ids,
            {x: i for i, x in enumerate(ids)},
            secs("sched_dep"),
            secs("sched_arr"),
            legs["tail_no"].astype(str).to_numpy(),
            legs["origin"].astype(str).to_numpy(),
            legs["dest"].astype(str).to_numpy(),
        )

    def __len__(self) -> int:
        return len(self.leg_ids)


@dataclass
class DutySpec:
    """Everything needed to score one crew's duty on many paths."""

    crew_id: str
    pairing_id: str
    leg_ids: tuple[str, ...]
    idx: np.ndarray
    deadhead: np.ndarray
    report_s: float
    fdp_limit: float
    ft_limit: float
    rest_before_violation: bool
    hist_fdp_s: np.ndarray  # (report, last arrival) of every earlier duty
    hist_flown_s: np.ndarray  # (departure, arrival) of every leg flown in them
    next_report_s: float | None
    hist_release_before_next_s: float
    connections: list[tuple[int, int]] = field(default_factory=list)
    base: str = ""


@dataclass
class SpecResult:
    breach: np.ndarray
    missed: np.ndarray
    codes: dict[str, np.ndarray]


def _ts(dt) -> float:
    return dt.timestamp()


def _spans(pairs) -> np.ndarray:
    return np.array([(_ts(a), _ts(b)) for a, b in pairs], dtype=float).reshape(-1, 2)


def hours_inside(spans: np.ndarray, start: np.ndarray, end: np.ndarray) -> np.ndarray:
    """Per path, the hours of all spans that lie inside [start, end] (seconds since the epoch)."""
    lo = np.maximum(spans[None, :, 0], start[:, None])
    hi = np.minimum(spans[None, :, 1], end[:, None])
    return np.maximum(hi - lo, 0.0).sum(axis=1) / HOUR


def make_spec(
    rules: RuleSet,
    table: LegTable,
    crew_id: str,
    pairing_id: str,
    legs: list[Leg],
    history: list[Duty],
    next_duty: Duty | None,
    base: str = "",
) -> DutySpec:
    """Build a spec from the planned legs (in duty order), the crew's earlier duties and its next duty."""
    planned = Duty(tuple(legs), rules.report_before, rules.release_after)
    idx = np.array([table.index[leg.leg_id] for leg in legs], dtype=np.int64)
    rest_rule = rules.rule("min_rest")
    rest_violation = False
    if rest_rule is not None:
        rest = rest_before(history, planned)
        rest_violation = rest is not None and rest < rest_rule["hours"] - EPS
    next_report = None
    rel_before = -np.inf
    if next_duty is not None:
        next_report = _ts(next_duty.report)
        rels = [_ts(d.release) for d in history if _ts(d.report) < next_report]
        rel_before = max(rels) if rels else -np.inf
    tails = table.tail[idx]
    conns = [(i, i + 1) for i in range(len(legs) - 1) if tails[i] != tails[i + 1]]
    return DutySpec(
        crew_id=crew_id,
        pairing_id=pairing_id,
        leg_ids=tuple(leg.leg_id for leg in legs),
        idx=idx,
        deadhead=np.array([leg.deadhead for leg in legs], dtype=bool),
        report_s=_ts(planned.report),
        fdp_limit=rules.fdp_limit(planned),
        ft_limit=rules.flight_time_limit(planned),
        rest_before_violation=rest_violation,
        hist_fdp_s=_spans((d.report, d.last_arr) for d in history),
        hist_flown_s=_spans((leg.dep, leg.arr) for d in history for leg in d.legs if not leg.deadhead),
        next_report_s=next_report,
        hist_release_before_next_s=rel_before,
        connections=conns,
        base=base,
    )


class BreachScorer:
    def __init__(self, rules: RuleSet, table: LegTable, min_connect: float = MIN_CREW_CONNECT) -> None:
        self.rules = rules
        self.table = table
        self.min_connect = min_connect
        self.release_s = rules.release_after.total_seconds()

    def evaluate(self, spec: DutySpec, dep_delay: np.ndarray, arr_delay: np.ndarray) -> SpecResult:
        """dep_delay and arr_delay are (paths, legs-of-table) minutes."""
        d = dep_delay[:, spec.idx]
        a = arr_delay[:, spec.idx]
        dep_s = self.table.sched_dep[spec.idx] + d * 60.0
        arr_s = self.table.sched_arr[spec.idx] + a * 60.0
        n = dep_s.shape[0]
        last_arr = arr_s[:, -1]
        fdp = (last_arr - spec.report_s) / HOUR
        ft = ((arr_s - dep_s) * ~spec.deadhead).sum(axis=1) / HOUR
        codes: dict[str, np.ndarray] = {}
        for rule in self.rules.rules:
            kind, code = rule["type"], rule["code"]
            if kind == "fdp_max_table":
                hit = fdp > spec.fdp_limit + EPS
            elif kind == "flight_time_max_table":
                hit = ft > spec.ft_limit + EPS
            elif kind == "min_rest":
                hit = np.full(n, spec.rest_before_violation)
                if spec.next_report_s is not None:
                    prev_release = np.maximum(spec.hist_release_before_next_s, last_arr + self.release_s)
                    rest = (spec.next_report_s - prev_release) / HOUR
                    hit = hit | (rest < rule["hours"] - EPS)
            else:  # cumulative_fdp | cumulative_flight_time
                start = last_arr - rule["window_hours"] * HOUR
                spans = spec.hist_fdp_s if kind == "cumulative_fdp" else spec.hist_flown_s
                today = fdp if kind == "cumulative_fdp" else ft
                hit = hours_inside(spans, start, last_arr) + today > rule["max_hours"] + EPS
            codes[code] = codes[code] | hit if code in codes else hit
        breach = np.zeros(n, dtype=bool)
        for hit in codes.values():
            breach |= hit
        missed = np.zeros(n, dtype=bool)
        for i, j in spec.connections:
            missed |= dep_s[:, j] < arr_s[:, i] + self.min_connect * 60.0
        return SpecResult(breach, missed, codes)


def delayed_duty(rules: RuleSet, legs: list[Leg], dep_delay: list[float], arr_delay: list[float]) -> Duty:
    """The duty with delayed legs and the report kept at its scheduled time (for RuleSet.check)."""
    moved = tuple(
        Leg(
            shift(leg.dep, timedelta(minutes=float(dd))),
            shift(leg.arr, timedelta(minutes=float(ad))),
            leg.deadhead,
            leg.leg_id,
        )
        for leg, dd, ad in zip(legs, dep_delay, arr_delay, strict=True)
    )
    return Duty(moved, rules.report_before + timedelta(minutes=float(dep_delay[0])), rules.release_after)


def check_codes(rules: RuleSet, history: list[Duty], today: Duty, next_duty: Duty | None) -> set[str]:
    """Reference verdict from RuleSet.check: today's codes plus MIN_REST if the next duty loses its rest."""
    codes = set(rules.check(history, today).codes)
    rest = rules.rule("min_rest")
    if next_duty is not None and rest is not None and rest["code"] in rules.check([*history, today], next_duty).codes:
        codes.add(rest["code"])
    return codes
