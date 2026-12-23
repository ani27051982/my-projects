"""Grounding check: every number, time, flight number, id and airport code in a briefing must come from
the fact sheet. A text that invents one is rejected."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import re
from dataclasses import dataclass, field

from crewops.briefing.facts import TOKEN, FactSheet, is_airport_code

# Upper-case words that are aviation shorthand, not airport codes, even where an airport has that code.
ABBREVIATIONS = frozenset(
    {
        "ATC",
        "ETA",
        "ETD",
        "FDP",
        "ILS",
        "NOTAM",
        "RWY",
        "TWY",
        "UTC",
        "TFR",
        "AGL",
        "AMSL",
        "CLSD",
        "MEL",
        "WIP",
        "IFR",
        "VFR",
        "IMC",
        "VMC",
        "AND",
        "FOR",
        "THE",
        "NOT",
        "ALL",
        "ARE",
        "CREW",
        "OPS",
        "SWAP",
        "RSV",
        "AVBL",
    }
)


@dataclass
class GroundingResult:
    grounded: bool
    ungrounded: list[str] = field(default_factory=list)


class GroundingCheck:
    def check(self, text: str, facts: FactSheet) -> GroundingResult:
        allowed = facts.allowed_tokens()
        airports = facts.airports()

        def stray_airport(word: str) -> bool:
            return (
                word.isupper()
                and 3 <= len(word) <= 4
                and word not in ABBREVIATIONS
                and word not in airports
                and is_airport_code(word)
            )

        def grounded(part: str) -> bool:
            return part in allowed if any(c.isdigit() for c in part) else not stray_airport(part)

        bad: list[str] = []
        for raw in TOKEN.findall(text):
            token = raw.rstrip(".:/-,")
            if not token or token in allowed:
                continue
            parts = [p for p in re.split(r"[-/]", token) if p]
            if not all(grounded(p) for p in parts):
                bad.append(token)
        unique = list(dict.fromkeys(bad))
        return GroundingResult(not unique, unique)
