"""Stand-in NOTAM reader: deterministic regular-expression rules, not a language model.

It returns the same JSON object the model is asked for, so the service, the cache, the review queue
and the tests all run without a model. Its confidence is a rule score, not a probability from a model.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

POLICY: dict[str, tuple[str, int]] = {
    "AD_CLOSED": ("CLOSED", 100),
    "RWY_CLOSED": ("REDUCED", 25),
    "ILS_US": ("REDUCED", 10),
    "AIRSPACE_RESTRICTION": ("REDUCED", 15),
    "TWY_CLOSED": ("NONE", 0),
    "OBST_LIGHTS_US": ("NONE", 0),
    "FUEL_UNAVAILABLE": ("NONE", 0),
    "OTHER": ("NONE", 0),
}

QCODE_TYPE = {
    "QMRLC": "RWY_CLOSED",
    "QICAS": "ILS_US",
    "QICXX": "ILS_US",
    "QMXLC": "TWY_CLOSED",
    "QRTCA": "AIRSPACE_RESTRICTION",
    "QOLAS": "OBST_LIGHTS_US",
    "QFUAU": "FUEL_UNAVAILABLE",
    "QFALC": "AD_CLOSED",
}

_ID = re.compile(r"^\s*([A-Z]\d{4}/\d{2})\s+NOTAM[NRC]", re.M)
_AIRPORT = re.compile(r"A\)\s*([A-Z]{4})\b")
_START = re.compile(r"B\)\s*(\d{10})\b")
_END = re.compile(r"C\)\s*(\d{10}|PERM)(\s+EST)?")
_QCODE = re.compile(r"Q\)\s*[A-Z]{4}/(Q[A-Z]{4})")
_E = re.compile(r"E\)\s*(.*)", re.S)
_RWY_CLOSED = re.compile(r"RWY\s+(\d{1,2}[LCR]?/\d{1,2}[LCR]?)\s+(?:CLSD|CLOSED)")
_ILS_END = re.compile(r"(?:ILS\s+RWY\s+(\d{1,2}[LCR]?)\b|RWY\s+(\d{1,2}[LCR]?)\s+ILS)")
_TWY = re.compile(r"TWY\s+([A-Z]{1,2}\d?)\s+(?:CLSD|CLOSED)")


def stamp(value: str) -> datetime:
    """ICAO YYMMDDHHMM in UTC."""
    return datetime.strptime(value, "%y%m%d%H%M").replace(tzinfo=UTC)


def norm_end(end: str) -> str:
    """Runway end with a two-digit number: 4L -> 04L."""
    found = re.fullmatch(r"(\d{1,2})([LCR]?)", end.strip())
    if not found:
        return end.strip()
    return f"{int(found.group(1)):02d}{found.group(2)}"


def norm_runway(runway: str | None) -> str | None:
    """Runway pair written low end first with two-digit numbers (22R/4L -> 04L/22R)."""
    if runway is None:
        return None
    ends = [norm_end(e) for e in runway.split("/")]
    return "/".join(sorted(ends))


def body_of(text: str) -> str:
    """Item E on one line, in capitals."""
    found = _E.search(text.upper())
    return " ".join(found.group(1).split()) if found else ""


def closed_runways(body: str) -> set[str | None]:
    return {norm_runway(r) for r in _RWY_CLOSED.findall(body)}


def ils_ends(body: str) -> set[str | None]:
    return {norm_runway(a or b) for a, b in _ILS_END.findall(body)}


def estimated_end(text: str) -> bool:
    found = _END.search(text.upper())
    return bool(found and found.group(2))


def classify(body: str) -> str:
    if re.search(r"\bAD\s+CLSD\b|AERODROME\s+CLOSED", body):
        return "AD_CLOSED"
    if re.search(r"\bILS\b", body):
        return "ILS_US"
    if _RWY_CLOSED.search(body):
        return "RWY_CLOSED"
    if _TWY.search(body):
        return "TWY_CLOSED"
    if re.search(r"\bOBST\b", body) and re.search(r"\bLGT|LIGHT", body):
        return "OBST_LIGHTS_US"
    if re.search(r"\bFUEL\b", body):
        return "FUEL_UNAVAILABLE"
    if re.search(r"\bTFR\b|RESTRICTED AREA|AIRSPACE RESTRICTION", body):
        return "AIRSPACE_RESTRICTION"
    return "OTHER"


def parse(text: str) -> dict[str, Any]:
    """Rule-based reading of one NOTAM into the model's JSON shape."""
    text = text.upper()
    confidence = 0.95
    notam_id = _ID.search(text)
    airport = _AIRPORT.search(text)
    start_m = _START.search(text)
    end_m = _END.search(text)
    body = body_of(text)
    kind = classify(body)

    qcode = _QCODE.search(text)
    if qcode and QCODE_TYPE.get(qcode.group(1)) not in (None, kind):
        confidence = min(confidence, 0.6)  # the Q code and the plain text disagree
    if kind == "OTHER":
        confidence = min(confidence, 0.3)

    runway = taxiway = None
    if kind == "RWY_CLOSED":
        found = _RWY_CLOSED.search(body)
        runway = norm_runway(found.group(1)) if found else None
    elif kind == "ILS_US":
        found = _ILS_END.search(body)
        runway = norm_end(found.group(1) or found.group(2)) if found else None
        if runway is None:
            confidence = min(confidence, 0.4)
    elif kind == "TWY_CLOSED":
        taxiway = _TWY.search(body).group(1)  # type: ignore[union-attr] - classify() found it

    start = stamp(start_m.group(1)) if start_m else datetime(1970, 1, 1, tzinfo=UTC)
    if not (notam_id and airport and start_m):
        confidence = min(confidence, 0.2)
    estimated = estimated_end(text)
    if end_m and end_m.group(1) != "PERM":
        end = stamp(end_m.group(1))
    else:  # permanent or missing end: no window can be planned around, so a person must look
        end = start + timedelta(days=3650)
        confidence = min(confidence, 0.3)
    if estimated:
        confidence = min(confidence, 0.7)

    effect, reduction = POLICY[kind]
    return {
        "notam_id": notam_id.group(1) if notam_id else "UNKNOWN",
        "airport": airport.group(1) if airport else "ZZZZ",
        "type": kind,
        "runway": runway,
        "taxiway": taxiway,
        "start": start.isoformat().replace("+00:00", "Z"),
        "end": end.isoformat().replace("+00:00", "Z"),
        "end_estimated": estimated,
        "capacity_effect": effect,
        "capacity_reduction_pct": reduction,
        "confidence": confidence,
    }
