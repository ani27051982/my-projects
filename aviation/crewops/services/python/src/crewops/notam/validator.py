"""Checks a parser's answer against the schema and against the raw NOTAM text.

Anything that fails a check, or whose confidence is under CONFIDENCE_MIN, goes to a person. So does a NOTAM with
daily hours (item D), because the parsed event holds one closure from start to end.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from pydantic import ValidationError

from crewops.data.notam_gen import RUNWAYS
from crewops.notam import standin
from crewops.notam.schema import CapacityEffect, NotamType, ParsedNotam

NEEDS_RUNWAY = {NotamType.RWY_CLOSED, NotamType.ILS_US}


@cache
def _icao() -> frozenset[str]:
    import airportsdata

    return frozenset(airportsdata.load("ICAO"))


def runway_ends_in(text: str) -> set[str]:
    """Every runway end named after RWY or THR in the text, normalised (4L -> 04L)."""
    ends: set[str] = set()
    for group in re.findall(r"(?:RWY|THR)\s+([0-9LCR/]+)", text.upper()):
        ends.update(standin.norm_end(e) for e in group.split("/") if e)
    return ends


def daily_hours(text: str) -> bool:
    """True when the NOTAM has an item D (it applies only at certain hours between items B and C)."""
    head = re.split(r"(?:^|\s)E\)", text.upper(), maxsplit=1)[0]
    return re.search(r"(?:^|\s)D\)\s*\S", head) is not None


def reading_issues(p: ParsedNotam, text: str) -> list[str]:
    """Where a machine's reading differs from the keywords of the text or from the planning table."""
    body = standin.body_of(text)
    issues = []
    kind = standin.classify(body)
    if p.type.value != kind:
        issues.append(f"type {p.type.value}, but the text reads as {kind}")
    effect, percent = standin.POLICY[p.type.value]
    if (p.capacity_effect.value, p.capacity_reduction_pct) != (effect, percent):
        issues.append(f"capacity {p.capacity_effect.value} {p.capacity_reduction_pct}% is not {effect} {percent}%")
    if p.type in NEEDS_RUNWAY and p.runway is not None:
        named = standin.closed_runways(body) if p.type == NotamType.RWY_CLOSED else standin.ils_ends(body)
        if named != {standin.norm_runway(p.runway)}:
            word = "closed runway" if p.type == NotamType.RWY_CLOSED else "ILS runway"
            issues.append(f"runway {p.runway} is not the one {word} of the text ({', '.join(sorted(named)) or 'none'})")
    if p.end_estimated != standin.estimated_end(text):
        issues.append("end_estimated does not match EST in item C")
    if daily_hours(text):
        issues.append("daily_hours: item D limits the hours of each day, but the event would close whole days")
    return issues


@dataclass
class ValidationResult:
    parsed: ParsedNotam | None
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.parsed is not None and not self.issues


class NotamValidator:
    def __init__(self, confidence_min: float = 0.8, runways: dict[str, tuple[str, ...]] | None = None) -> None:
        self.confidence_min = confidence_min
        self.runways = RUNWAYS if runways is None else runways

    def schema(self, raw: dict[str, Any] | ParsedNotam) -> ValidationResult:
        if isinstance(raw, ParsedNotam):
            return ValidationResult(raw)
        try:
            return ValidationResult(ParsedNotam.model_validate(raw))
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'body'}: {e['msg']}" for e in exc.errors())
            return ValidationResult(None, [f"schema: {problems}"])

    def validate(self, raw: dict[str, Any] | ParsedNotam, text: str, machine: bool = True) -> ValidationResult:
        """`machine=False` is a person's correction: their judgement stands, only the facts are checked."""
        result = self.schema(raw)
        if result.parsed is None:
            return result
        p, upper, issues = result.parsed, text.upper(), result.issues

        if p.notam_id not in upper:
            issues.append(f"notam_id {p.notam_id} is not in the text")
        if p.airport not in _icao():
            issues.append(f"airport {p.airport} is not a known ICAO code")
        if not re.search(rf"A\)\s*{p.airport}\b", upper):
            issues.append(f"airport {p.airport} is not item A of the text")

        if p.runway is not None:
            named = runway_ends_in(upper)
            ends = [standin.norm_end(e) for e in p.runway.split("/")]
            missing = [e for e in ends if e not in named]
            if missing:
                issues.append(f"runway {p.runway} is not named in the text")
            known = self.runways.get(p.airport)
            if known is not None:
                known_ends = {standin.norm_end(e) for pair in known for e in pair.split("/")}
                pair_ok = len(ends) == 1 or standin.norm_runway(p.runway) in {standin.norm_runway(k) for k in known}
                if any(e not in known_ends for e in ends) or not pair_ok:
                    issues.append(f"runway {p.runway} does not belong to {p.airport}")
        elif p.type in NEEDS_RUNWAY:
            issues.append(f"{p.type.value} needs a runway")

        if p.taxiway is not None and not re.search(rf"TWY\s+{re.escape(p.taxiway)}\b", upper):
            issues.append(f"taxiway {p.taxiway} is not named in the text")

        if p.end <= p.start:
            issues.append("end is not after start")
        b = re.search(r"B\)\s*(\d{10})\b", upper)
        c = re.search(r"C\)\s*(\d{10})\b", upper)
        if b is None or standin.stamp(b.group(1)) != p.start:
            issues.append("start does not match item B")
        if c is None or standin.stamp(c.group(1)) != p.end:
            issues.append("end does not match item C")

        if p.type == NotamType.AD_CLOSED and p.capacity_effect != CapacityEffect.CLOSED:
            issues.append("an aerodrome closure must have capacity_effect CLOSED")
        if machine:
            issues.extend(reading_issues(p, text))
            if p.confidence < self.confidence_min:
                issues.append(f"confidence {p.confidence:.2f} is under {self.confidence_min:.2f}")
        return result
