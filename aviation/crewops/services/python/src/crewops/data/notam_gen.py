"""Seeded generator of synthetic NOTAMs in ICAO-like text, each with its gold structured label.

The airports and runway designators are real; the NOTAMs themselves are invented. The labelled
set (ml/data/notams-300.jsonl) is used to evaluate the NOTAM parser.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Real runway pairs (as published in each airport's diagram) for the airports used here.
RUNWAYS: dict[str, tuple[str, ...]] = {
    "KJFK": ("04L/22R", "04R/22L", "13L/31R", "13R/31L"),
    "KLGA": ("04/22", "13/31"),
    "KEWR": ("04L/22R", "04R/22L", "11/29"),
    "KORD": ("04L/22R", "04R/22L", "09L/27R", "09R/27L", "09C/27C", "10L/28R", "10C/28C", "10R/28L"),
    "KATL": ("08L/26R", "08R/26L", "09L/27R", "09R/27L", "10/28"),
    "KDFW": ("13L/31R", "13R/31L", "17C/35C", "17L/35R", "17R/35L", "18L/36R", "18R/36L"),
    "KDEN": ("07/25", "08/26", "16L/34R", "16R/34L", "17L/35R", "17R/35L"),
    "KLAX": ("06L/24R", "06R/24L", "07L/25R", "07R/25L"),
    "KSFO": ("01L/19R", "01R/19L", "10L/28R", "10R/28L"),
    "KBOS": ("04L/22R", "04R/22L", "09/27", "14/32", "15L/33R", "15R/33L"),
    "KSEA": ("16L/34R", "16C/34C", "16R/34L"),
    "KMIA": ("08L/26R", "08R/26L", "09/27", "12/30"),
    "KCLT": ("05/23", "18C/36C", "18L/36R", "18R/36L"),
}

# FIR that each airport sits in, used in the Q) line.
FIR: dict[str, str] = {
    "KJFK": "KZNY",
    "KLGA": "KZNY",
    "KEWR": "KZNY",
    "KORD": "KZAU",
    "KATL": "KZTL",
    "KDFW": "KZFW",
    "KDEN": "KZDV",
    "KLAX": "KZLA",
    "KSFO": "KZOA",
    "KBOS": "KZBW",
    "KSEA": "KZSE",
    "KMIA": "KZMA",
    "KCLT": "KZTL",
}

TAXIWAYS = ("A", "B", "C", "D", "E", "F", "G", "H", "J", "K", "L", "M", "P", "Q", "S", "T", "V", "W", "Y", "Z")

TYPES = ("RWY_CLOSED", "ILS_US", "TWY_CLOSED", "AIRSPACE_RESTRICTION", "OBST_LIGHTS_US", "FUEL_UNAVAILABLE")

QCODE = {
    "RWY_CLOSED": "QMRLC",
    "ILS_US": "QICAS",
    "TWY_CLOSED": "QMXLC",
    "AIRSPACE_RESTRICTION": "QRTCA",
    "OBST_LIGHTS_US": "QOLAS",
    "FUEL_UNAVAILABLE": "QFUAU",
    "AD_CLOSED": "QFALC",
}

# Capacity effect and the reduction used for planning, by NOTAM type.
EFFECT = {
    "RWY_CLOSED": ("REDUCED", 25),
    "ILS_US": ("REDUCED", 10),
    "TWY_CLOSED": ("NONE", 0),
    "AIRSPACE_RESTRICTION": ("REDUCED", 15),
    "OBST_LIGHTS_US": ("NONE", 0),
    "FUEL_UNAVAILABLE": ("NONE", 0),
    "AD_CLOSED": ("CLOSED", 100),
}

_RWY_PHRASES = (
    "RWY {rwy} CLSD",
    "RWY {rwy} CLSD DUE TO MAINT",
    "RWY {rwy} CLSD DUE WIP",
    "RWY {rwy} CLSD EXC TAX",
    "RWY {rwy} CLOSED FOR RESURFACING",
    "RWY {rwy} CLSD. RWY {other} AVBL",
)
_ILS_PHRASES = ("ILS RWY {end} U/S", "RWY {end} ILS UNSERVICEABLE", "ILS RWY {end} GP U/S", "RWY {end} ILS LLZ U/S")
_TWY_PHRASES = ("TWY {twy} CLSD", "TWY {twy} CLSD BTN TWY {twy2} AND TWY {twy3}", "TWY {twy} CLOSED DUE WIP")
_AIRSPACE_PHRASES = (
    "TEMPORARY RESTRICTED AREA ACT RADIUS {radius}NM SFC-{ceiling}FT AGL DUE VIP MOVEMENT",
    "AIRSPACE RESTRICTION ACT WI {radius}NM OF AD SFC-{ceiling}FT DUE AIRSHOW",
    "TFR ACT {radius}NM RADIUS SFC-{ceiling}FT AMSL DUE SPACE OPS",
)
_OBST_PHRASES = (
    "OBST LGT U/S ON CRANE {height}FT AMSL {dist}NM {dir} OF THR {end}",
    "OBST LIGHTS UNSERVICEABLE TOWER {height}FT AMSL {dist}NM {dir} OF AD",
)
_FUEL_PHRASES = ("FUEL JET A1 NOT AVBL", "JET A1 FUEL UNAVAILABLE DUE SUPPLY SHORTAGE", "FUEL NOT AVBL EXC EMERG")


@dataclass(frozen=True)
class Example:
    text: str
    gold: dict[str, Any]

    def to_json(self) -> dict[str, Any]:
        return {"text": self.text, "gold": self.gold}


def _ends(runway: str) -> tuple[str, ...]:
    return tuple(runway.split("/"))


def _stamp(t: datetime) -> str:
    return t.strftime("%y%m%d%H%M")


def _coords(icao: str) -> str:
    """Q-line position from the airportsdata package, rounded to whole minutes."""
    db = _icao_db()
    if icao not in db:  # every airport above is in the package; a stand-in position otherwise
        return "0000N00000W"
    lat, lon = float(db[icao]["lat"]), float(db[icao]["lon"])

    def dm(value: float, width: int) -> str:
        whole = int(abs(value))
        minutes = round((abs(value) - whole) * 60)
        if minutes == 60:
            whole, minutes = whole + 1, 0
        return f"{whole:0{width}d}{minutes:02d}"

    return f"{dm(lat, 2)}{'N' if lat >= 0 else 'S'}{dm(lon, 3)}{'W' if lon < 0 else 'E'}"


_DB: dict[str, dict] = {}


def _icao_db() -> dict[str, dict]:
    if not _DB:
        import airportsdata

        _DB.update(airportsdata.load("ICAO"))
    return _DB


class NotamGenerator:
    """Makes NOTAM text and gold labels; the same seed always gives the same NOTAMs."""

    def __init__(self, seed: int = 7, base: datetime | None = None) -> None:
        self.rng = random.Random(seed)
        self.base = base or datetime(2026, 12, 1, tzinfo=UTC)
        self.serial = 1000

    def one(self) -> Example:
        rng = self.rng
        icao = rng.choice(sorted(RUNWAYS))
        kind = rng.choices(TYPES, weights=(30, 18, 18, 12, 11, 11))[0]
        if kind == "RWY_CLOSED" and rng.random() < 0.07:
            kind = "AD_CLOSED"
        start = self.base + timedelta(
            days=rng.randrange(0, 60), hours=rng.randrange(0, 24), minutes=rng.choice((0, 15, 30, 45))
        )
        end = start + timedelta(hours=rng.choice((1, 2, 3, 4, 6, 8, 12, 24, 48, 72)))
        self.serial += rng.randrange(1, 9)
        notam_id = f"{rng.choice('ABC')}{self.serial:04d}/{start:%y}"
        runway = taxiway = None
        extras: dict[str, Any] = {}
        if kind == "RWY_CLOSED":
            runway = rng.choice(RUNWAYS[icao])
            others = [r for r in RUNWAYS[icao] if r != runway]
            written = runway
            if rng.random() < 0.1:  # some offices write the pair high end first
                written = "/".join(reversed(_ends(runway)))
            body = rng.choice(_RWY_PHRASES).format(rwy=written, other=rng.choice(others))
            scope = "IV/NBO/A"
        elif kind == "AD_CLOSED":
            body = rng.choice(("AD CLSD", "AD CLSD TO ALL TFC", "AERODROME CLOSED DUE TO SNOW REMOVAL"))
            scope = "IV/NBO/A"
        elif kind == "ILS_US":
            runway = rng.choice(_ends(rng.choice(RUNWAYS[icao])))
            body = rng.choice(_ILS_PHRASES).format(end=runway)
            scope = "IV/BO/A"
        elif kind == "TWY_CLOSED":
            taxiway, twy2, twy3 = rng.sample(TAXIWAYS, 3)
            body = rng.choice(_TWY_PHRASES).format(twy=taxiway, twy2=twy2, twy3=twy3)
            scope = "IV/M/A"
        elif kind == "AIRSPACE_RESTRICTION":
            extras = {"radius": rng.choice((3, 5, 10, 30)), "ceiling": rng.choice((3000, 5000, 18000))}
            body = rng.choice(_AIRSPACE_PHRASES).format(**extras)
            scope = "IV/BO/W"
        elif kind == "OBST_LIGHTS_US":
            body = rng.choice(_OBST_PHRASES).format(
                height=rng.randrange(150, 900, 10),
                dist=round(rng.uniform(0.3, 4.0), 1),
                dir=rng.choice(("N", "NE", "E", "SE", "S", "SW", "W", "NW")),
                end=rng.choice(_ends(rng.choice(RUNWAYS[icao]))),
            )
            scope = "IV/M/AE"
        else:
            body = rng.choice(_FUEL_PHRASES)
            scope = "IV/BO/A"
        estimated = rng.random() < 0.08
        lines = [
            f"{notam_id} NOTAMN",
            f"Q) {FIR[icao]}/{QCODE[kind]}/{scope}/000/999/{_coords(icao)}005",
            f"A) {icao} B) {_stamp(start)} C) {_stamp(end)}{' EST' if estimated else ''}",
        ]
        if rng.random() < 0.25:
            lines.append(
                f"D) DAILY {start:%H%M}-{end:%H%M}"
                if end - start < timedelta(days=1)
                else f"D) {start:%H%M}-{(start + timedelta(hours=2)):%H%M} DAILY"
            )
        lines.append(f"E) {body}")
        effect, reduction = EFFECT[kind]
        gold = {
            "notam_id": notam_id,
            "airport": icao,
            "type": kind,
            "runway": runway,
            "taxiway": taxiway,
            "start": start.isoformat().replace("+00:00", "Z"),
            "end": end.isoformat().replace("+00:00", "Z"),
            "end_estimated": estimated,
            "capacity_effect": effect,
            "capacity_reduction_pct": reduction,
        }
        return Example("\n".join(lines), gold)

    def many(self, n: int) -> list[Example]:
        return [self.one() for _ in range(n)]


def generate(n: int = 300, seed: int = 7) -> list[Example]:
    return NotamGenerator(seed).many(n)


def write_jsonl(examples: list[Example], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as fh:
        for ex in examples:
            fh.write(json.dumps(ex.to_json(), sort_keys=True) + "\n")
    return path


def read_jsonl(path: Path) -> list[Example]:
    return [Example(row["text"], row["gold"]) for row in map(json.loads, path.read_text().splitlines()) if row]
