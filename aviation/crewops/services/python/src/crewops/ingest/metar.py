"""A small METAR encoder and decoder for the fields CrewOps uses.

encode() writes a METAR-like line from an hourly observation (wind, gust, visibility, weather,
temperature, altimeter, hourly precipitation in the P group of the remarks); decode() reads the
same fields back from a real or simulated METAR line.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import math
import re
from datetime import datetime
from fractions import Fraction
from typing import Any

WIND = re.compile(r"\b(?P<dir>\d{3}|VRB)(?P<spd>\d{2,3})(?:G(?P<gust>\d{2,3}))?KT\b")
# M and P stand for less and more than the value that follows (M1/4SM is dense fog); the value is kept.
VIS = re.compile(r"\s(?:(?P<whole>\d{1,2})\s)?[MP]?(?P<num>\d{1,2})(?:/(?P<den>\d{1,2}))?SM\b")
TEMP = re.compile(r"\s(?P<t>M?\d{2})/(?P<d>M?\d{2})?\s")
REPORT_TYPE = re.compile(r"^\s*(?:METAR|SPECI)\s+")
PRECIP = re.compile(r"\bP(?P<p>\d{4})\b")
TIME = re.compile(r"\b(?P<day>\d{2})(?P<hh>\d{2})(?P<mm>\d{2})Z\b")


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _vis(miles: float) -> str:
    if miles >= 10:
        return "10SM"
    q = Fraction(round(miles * 4), 4)
    whole, frac = divmod(q, 1)
    if frac == 0:
        return f"{int(whole)}SM"
    return f"{int(whole)} {frac.numerator}/{frac.denominator}SM" if whole else f"{frac.numerator}/{frac.denominator}SM"


def _temp(c: float) -> str:
    v = int(round(c))
    return f"M{abs(v):02d}" if v < 0 else f"{v:02d}"


def encode(
    station: str,
    observed_at: datetime,
    temp_c: Any = None,
    wind_kt: Any = None,
    gust_kt: Any = None,
    visibility_mi: Any = None,
    precip_in: Any = None,
    wind_dir: int = 270,
) -> str:
    parts = [station, f"{observed_at:%d%H%M}Z", "AUTO"]
    wind, gust = _num(wind_kt), _num(gust_kt)
    if wind is not None:
        direction = "VRB" if wind < 6 else f"{wind_dir:03d}"
        parts.append(f"{direction}{int(round(wind)):02d}" + (f"G{int(round(gust)):02d}" if gust else "") + "KT")
    vis, precip = _num(visibility_mi), _num(precip_in)
    precip = None if precip is None else round(precip, 2)
    if vis is not None:
        parts.append(_vis(vis))
    if precip and precip > 0:
        parts.append("+TSRA" if precip >= 0.3 else "TSRA")
    elif vis is not None and vis < 3:
        parts.append("BR")
    temp = _num(temp_c)
    if temp is not None:
        parts.append(f"{_temp(temp)}/{_temp(temp - 4)}")
    parts.append("A2992")
    if precip is not None:
        parts += ["RMK", f"P{int(round(precip * 100)):04d}"]
    return " ".join(parts)


def decode(raw: str) -> dict[str, Any]:
    """Fields of a METAR line: station, day/hour/minute, wind, gust, visibility, temperature, precipitation."""
    raw = REPORT_TYPE.sub("", raw)
    text = f" {raw.strip()} "
    out: dict[str, Any] = {
        "station": raw.split()[0] if raw.strip() else None,
        "wind_kt": None,
        "gust_kt": None,
        "visibility_mi": None,
        "temp_c": None,
        "precip_in": None,
        "thunderstorm": "TS" in raw,
    }
    if m := TIME.search(text):
        out.update(day=int(m["day"]), hour=int(m["hh"]), minute=int(m["mm"]))
    if m := WIND.search(text):
        out["wind_kt"] = float(m["spd"])
        out["gust_kt"] = float(m["gust"]) if m["gust"] else None
    if m := VIS.search(text):
        whole = int(m["whole"]) if m["whole"] else 0
        frac = int(m["num"]) / int(m["den"]) if m["den"] else int(m["num"])
        out["visibility_mi"] = float(whole + frac) if m["den"] else float(frac)
    if m := TEMP.search(text):
        t = m["t"]
        out["temp_c"] = -float(t[1:]) if t.startswith("M") else float(t)
    if m := PRECIP.search(text):
        out["precip_in"] = int(m["p"]) / 100.0
    return out
