"""The fact sheet: the only thing a briefing may be written from. Built from structured events alone
(risk items, recovery options, parsed NOTAMs, weather), never from free text."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import cache
from typing import Any

from pydantic import BaseModel, Field, field_validator

TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9:/.,%\-]*")


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def fmt_time(value: datetime) -> str:
    """How every time is written in a briefing: 23 Dec 14:05Z."""
    return f"{value.day} {value:%b %H:%M}Z"


def fmt_pct(probability: float) -> str:
    return f"{round(probability * 100)}%"


def fmt_num(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:g}"


def flight_of(leg_id: str) -> str:
    """Flight number at the front of a leg id (AA123-JFK-20130101T0515 -> AA123)."""
    return leg_id.split("-", 1)[0]


class RiskFact(BaseModel):
    crew_id: str
    type: str
    probability: float = Field(ge=0, le=1)
    pairing_id: str
    leg_ids: list[str] = Field(default_factory=list)

    @property
    def flights(self) -> list[str]:
        return sorted({flight_of(leg) for leg in self.leg_ids})


class ChangeFact(BaseModel):
    type: str
    crew_id: str | None = None
    other_crew_id: str | None = None
    pairing_id: str | None = None
    other_pairing_id: str | None = None
    leg_id: str | None = None


class OptionFact(BaseModel):
    option_id: str
    rank: int
    cost: float
    robustness: float
    crews_changed: int | None = None
    changes: list[ChangeFact] = Field(default_factory=list)


class PlanFact(BaseModel):
    """The newest answer of the solver for one scenario."""

    scenario_id: str
    status: str
    options: list[OptionFact] = Field(default_factory=list)


class NotamFact(BaseModel):
    notam_id: str
    station: str
    runway: str | None = None
    start: datetime
    end: datetime
    capacity_effect: str

    @field_validator("start", "end")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return _utc(value)


class WeatherFact(BaseModel):
    station: str
    observed_at: datetime
    wind_kt: float | None = None
    gust_kt: float | None = None
    visibility_mi: float | None = None

    @field_validator("observed_at")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return _utc(value)


class FactSheet(BaseModel):
    shift_id: str
    generated_at: datetime
    risk_threshold: float | None = None  # None: no risk run seen yet
    risks: list[RiskFact] = Field(default_factory=list)
    plans: list[PlanFact] = Field(default_factory=list)
    notams: list[NotamFact] = Field(default_factory=list)
    weather: list[WeatherFact] = Field(default_factory=list)

    @field_validator("generated_at")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @staticmethod
    def build(
        shift_id: str,
        risk_event: dict[str, Any] | None = None,
        plan_events: Iterable[dict[str, Any]] = (),
        notam_events: Iterable[dict[str, Any]] = (),
        weather_events: Iterable[dict[str, Any]] = (),
        now: datetime | None = None,
    ) -> FactSheet:
        """From risk.items.v1, recovery.options.v1, notam.parsed.v1 and wx.observation.v1 payloads."""
        risks = [
            RiskFact.model_validate(
                {k: i[k] for k in ("crew_id", "type", "probability", "pairing_id")} | {"leg_ids": i.get("leg_ids", [])}
            )
            for i in (risk_event or {}).get("items", [])
        ]
        risks.sort(key=lambda r: -r.probability)
        plans = []
        for event in plan_events:
            options = [
                OptionFact.model_validate(
                    {k: o.get(k) for k in ("option_id", "rank", "cost", "robustness", "crews_changed", "changes")}
                )
                for o in event["options"]
            ]
            options.sort(key=lambda o: o.rank)
            plans.append(PlanFact(scenario_id=event["scenario_id"], status=event["status"], options=options))
        notams = [
            NotamFact(
                notam_id=n["notam_id"],
                station=n["station"],
                runway=n.get("runway"),
                start=datetime.fromisoformat(n["closure_start"]),
                end=datetime.fromisoformat(n["closure_end"]),
                capacity_effect=n["capacity_effect"],
            )
            for n in notam_events
        ]
        weather = [
            WeatherFact(
                station=w["station"],
                observed_at=datetime.fromisoformat(w["observed_at"]),
                wind_kt=w.get("wind_kt"),
                gust_kt=w.get("gust_kt"),
                visibility_mi=w.get("visibility_mi"),
            )
            for w in weather_events
        ]
        return FactSheet(
            shift_id=shift_id,
            generated_at=now or datetime.now(UTC),
            risk_threshold=(risk_event or {}).get("threshold"),
            risks=risks,
            plans=plans,
            notams=notams,
            weather=weather,
        )

    # Grounding vocabulary -------------------------------------------------------------------------
    def allowed_tokens(self) -> set[str]:
        """Every number, time, id and code a grounded text may contain, in each accepted spelling."""
        allowed: set[str] = set()

        def add_text(value: Any) -> None:
            if value is None:
                return
            for token in TOKEN.findall(str(value)):
                token = token.rstrip(".,:/-")
                allowed.add(token)
                allowed.update(p for p in re.split(r"[-/]", token) if p)

        def add_num(value: float | int | None) -> None:
            if value is None:
                return
            allowed.update({fmt_num(value), f"{value:g}", str(value)})
            if float(value).is_integer():
                allowed.add(str(int(value)))

        def add_time(value: datetime) -> None:
            allowed.update(
                {
                    f"{value:%H:%M}Z",
                    f"{value:%H%M}Z",
                    f"{value:%H:%M}",
                    f"{value:%H%M}",
                    str(value.day),
                    f"{value:%d}",
                    f"{value:%Y-%m-%d}",
                    value.isoformat(),
                    value.isoformat().replace("+00:00", "Z"),
                }
            )

        add_text(self.shift_id)
        add_time(self.generated_at)
        add_num(self.risk_threshold)
        if self.risk_threshold is not None:
            allowed.add(fmt_pct(self.risk_threshold))
        for count in (len(self.risks), len(self.plans), len(self.notams), len(self.weather)):
            add_num(count)
        for plan in self.plans:
            add_text(plan.scenario_id)
            add_num(len(plan.options))
        all_options = [o for plan in self.plans for o in plan.options]
        for r in self.risks:
            for value in (r.crew_id, r.pairing_id, *r.leg_ids, *r.flights):
                add_text(value)
            add_num(r.probability)
            allowed.update({fmt_pct(r.probability), f"{r.probability:.2f}"})
        for o in all_options:
            add_text(o.option_id)
            for number in (o.rank, o.cost, o.robustness, o.crews_changed):
                add_num(number)
            allowed.add(fmt_pct(o.robustness))
            for c in o.changes:
                for value in (c.crew_id, c.other_crew_id, c.pairing_id, c.other_pairing_id, c.leg_id):
                    add_text(value)
                if c.leg_id:
                    add_text(flight_of(c.leg_id))
        for n in self.notams:
            for value in (n.notam_id, n.station, n.runway):
                add_text(value)
            add_time(n.start)
            add_time(n.end)
        for w in self.weather:
            add_text(w.station)
            add_time(w.observed_at)
            for number in (w.wind_kt, w.gust_kt, w.visibility_mi):
                add_num(number)
        return allowed

    def airports(self) -> set[str]:
        """Airport codes named in the facts, with each one's IATA/ICAO twin."""
        codes = {n.station for n in self.notams} | {w.station for w in self.weather}
        for r in self.risks:
            codes.update(p for leg in r.leg_ids for p in leg.split("-")[1:] if p.isalpha())
        for o in (o for plan in self.plans for o in plan.options):
            codes.update(p for c in o.changes if c.leg_id for p in c.leg_id.split("-")[1:] if p.isalpha())
        twins = {twin for code in codes if (twin := airport_twin(code))}
        return codes | twins


@cache
def _airport_tables() -> tuple[dict[str, dict], dict[str, dict]]:
    import airportsdata

    return airportsdata.load("IATA"), airportsdata.load("ICAO")


def is_airport_code(code: str) -> bool:
    iata, icao = _airport_tables()
    return (len(code) == 3 and code in iata) or (len(code) == 4 and code in icao)


def airport_twin(code: str) -> str | None:
    iata, icao = _airport_tables()
    if len(code) == 3 and code in iata:
        return iata[code].get("icao") or None
    if len(code) == 4 and code in icao:
        return icao[code].get("iata") or None
    return None
