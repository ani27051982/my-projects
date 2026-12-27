"""Duty-time rules: loading a rule set and checking duty periods against it.

This is the Python half of the two independent legality checks; the Java LegalityGuard is the
other. Both must give the same verdict on every case in rules/fixtures.

Every length of time here is real time. Python subtracts two local times of the same zone by the wall clock, which
is an hour out on a clock-change night, so lengths and shifts go through UTC. Only the limit tables read the clock.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

from crewops.common.paths import rules_dir

HOUR = 3600.0


def shift(at: datetime, by: timedelta) -> datetime:
    """`at` moved by a real length of time, in the same time zone."""
    return (at.astimezone(UTC) + by).astimezone(at.tzinfo)


def hours_between(start: datetime, end: datetime) -> float:
    return (end.timestamp() - start.timestamp()) / HOUR


def overlap_hours(start: datetime, end: datetime, window_start_s: float, window_end_s: float) -> float:
    """Hours of [start, end] that lie inside the window (given in epoch seconds)."""
    return max(min(end.timestamp(), window_end_s) - max(start.timestamp(), window_start_s), 0.0) / HOUR


@dataclass(frozen=True)
class Leg:
    dep: datetime
    arr: datetime
    deadhead: bool = False
    leg_id: str = ""

    @property
    def block_hours(self) -> float:
        return hours_between(self.dep, self.arr)


@dataclass(frozen=True)
class Duty:
    legs: tuple[Leg, ...]
    report_offset: timedelta = timedelta(minutes=60)
    release_offset: timedelta = timedelta(minutes=30)

    @cached_property
    def report(self) -> datetime:
        return shift(self.legs[0].dep, -self.report_offset)

    @property
    def last_arr(self) -> datetime:
        return self.legs[-1].arr

    @cached_property
    def release(self) -> datetime:
        return shift(self.last_arr, self.release_offset)

    @cached_property
    def fdp_hours(self) -> float:
        return hours_between(self.report, self.last_arr)

    @cached_property
    def flight_hours(self) -> float:
        return sum(leg.block_hours for leg in self.legs if not leg.deadhead)

    def fdp_hours_within(self, start_s: float, end_s: float) -> float:
        """The part of the flight duty period inside a window (epoch seconds)."""
        return overlap_hours(self.report, self.last_arr, start_s, end_s)

    def flight_hours_within(self, start_s: float, end_s: float) -> float:
        """The part of the flown legs inside a window (epoch seconds)."""
        return sum(overlap_hours(leg.dep, leg.arr, start_s, end_s) for leg in self.legs if not leg.deadhead)

    @property
    def segments(self) -> int:
        return sum(1 for leg in self.legs if not leg.deadhead)


@dataclass(frozen=True)
class Violation:
    code: str
    detail: str


@dataclass
class Verdict:
    violations: list[Violation] = field(default_factory=list)

    @property
    def legal(self) -> bool:
        return not self.violations

    @property
    def codes(self) -> list[str]:
        return sorted({v.code for v in self.violations})


def _hm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


@dataclass(frozen=True)
class RuleSet:
    rule_set_id: str
    version: int
    report_before: timedelta
    release_after: timedelta
    rules: tuple[dict[str, Any], ...]

    @staticmethod
    def from_dict(body: dict[str, Any]) -> RuleSet:
        known = {"fdp_max_table", "flight_time_max_table", "min_rest", "cumulative_fdp", "cumulative_flight_time"}
        for rule in body["rules"]:
            if rule["type"] not in known:
                raise ValueError(f"unknown rule type {rule['type']}")
        return RuleSet(
            rule_set_id=body["rule_set_id"],
            version=int(body["version"]),
            report_before=timedelta(minutes=body.get("report_before_departure_minutes", 60)),
            release_after=timedelta(minutes=body.get("release_after_arrival_minutes", 30)),
            rules=tuple(body["rules"]),
        )

    @staticmethod
    def load(path: Path | None = None) -> RuleSet:
        path = path or rules_dir() / "part117.json"
        return RuleSet.from_dict(json.loads(path.read_text()))

    def duty(self, legs: list[Leg] | tuple[Leg, ...]) -> Duty:
        return Duty(tuple(sorted(legs, key=lambda leg: leg.dep.timestamp())), self.report_before, self.release_after)

    def rule(self, rule_type: str) -> dict[str, Any] | None:
        return next((r for r in self.rules if r["type"] == rule_type), None)

    # Limits ---------------------------------------------------------------------------------
    @staticmethod
    def _band(bands: list[dict[str, Any]], at: datetime) -> dict[str, Any]:
        clock = at.timetz().replace(tzinfo=None, second=0, microsecond=0)
        for band in bands:
            if _hm(band["from"]) <= clock <= _hm(band["to"]):
                return band
        raise ValueError(f"no band covers {clock}")

    def fdp_limit(self, duty: Duty) -> float:
        rule = self.rule("fdp_max_table")
        assert rule is not None
        band = self._band(rule["bands"], duty.report)
        col = min(max(duty.segments, 1), len(rule["segments_columns"])) - 1
        return float(band["hours"][col])

    def flight_time_limit(self, duty: Duty) -> float:
        rule = self.rule("flight_time_max_table")
        assert rule is not None
        return float(self._band(rule["bands"], duty.report)["hours"])

    # Checks -----------------------------------------------------------------------------------
    def check(self, history: list[Duty], proposed: Duty) -> Verdict:
        """Check one proposed duty period against the crew's earlier duties."""
        verdict = Verdict()
        for rule in self.rules:
            kind = rule["type"]
            code = rule["code"]
            if kind == "fdp_max_table" and proposed.fdp_hours > self.fdp_limit(proposed) + 1e-9:
                verdict.violations.append(
                    Violation(code, f"FDP {proposed.fdp_hours:.2f} h over {self.fdp_limit(proposed):.2f} h")
                )
            elif kind == "flight_time_max_table" and proposed.flight_hours > self.flight_time_limit(proposed) + 1e-9:
                verdict.violations.append(
                    Violation(
                        code, f"flight time {proposed.flight_hours:.2f} h over {self.flight_time_limit(proposed):.2f} h"
                    )
                )
            elif kind == "min_rest":
                rest = rest_before(history, proposed)
                if rest is not None:
                    if rest < rule["hours"] - 1e-9:
                        verdict.violations.append(Violation(code, f"rest {rest:.2f} h under {rule['hours']} h"))
            elif kind in ("cumulative_fdp", "cumulative_flight_time"):
                end_s = proposed.last_arr.timestamp()
                start_s = end_s - rule["window_hours"] * HOUR
                within = Duty.fdp_hours_within if kind == "cumulative_fdp" else Duty.flight_hours_within
                # A duty that began before the window opened counts with the part inside it.
                total = sum(within(d, start_s, end_s) for d in [*history, proposed])
                if total > rule["max_hours"] + 1e-9:
                    verdict.violations.append(
                        Violation(code, f"{total:.2f} h in {rule['window_hours']} h over {rule['max_hours']} h")
                    )
        return verdict


def rest_before(history: list[Duty], duty: Duty) -> float | None:
    """Real hours of rest between the crew's latest earlier release and this duty's report; None without one."""
    report_s = duty.report.timestamp()
    releases = [d.release.timestamp() for d in history if d.report.timestamp() < report_s]
    return (report_s - max(releases)) / HOUR if releases else None


def legs_from_json(items: list[dict[str, str]]) -> list[Leg]:
    return [
        Leg(
            datetime.fromisoformat(i["dep"]),
            datetime.fromisoformat(i["arr"]),
            bool(i.get("deadhead", False)),
            i.get("leg_id", ""),
        )
        for i in items
    ]
