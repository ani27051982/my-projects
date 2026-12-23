"""Pydantic schema for a parsed NOTAM, and the JSON Schema the language model must follow."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class NotamType(StrEnum):
    RWY_CLOSED = "RWY_CLOSED"
    ILS_US = "ILS_US"
    TWY_CLOSED = "TWY_CLOSED"
    AIRSPACE_RESTRICTION = "AIRSPACE_RESTRICTION"
    OBST_LIGHTS_US = "OBST_LIGHTS_US"
    FUEL_UNAVAILABLE = "FUEL_UNAVAILABLE"
    AD_CLOSED = "AD_CLOSED"
    OTHER = "OTHER"


class CapacityEffect(StrEnum):
    NONE = "NONE"
    REDUCED = "REDUCED"
    CLOSED = "CLOSED"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class ParsedNotam(BaseModel):
    """What the parser (model or stand-in) must return for one NOTAM."""

    model_config = ConfigDict(extra="forbid", use_enum_values=False)

    notam_id: str = Field(min_length=1)
    airport: str = Field(pattern=r"^[A-Z]{4}$", description="ICAO code of the aerodrome in item A")
    type: NotamType
    runway: str | None = Field(default=None, description="Runway pair such as 04L/22R, or one end for an ILS")
    taxiway: str | None = None
    start: datetime
    end: datetime
    end_estimated: bool = False
    capacity_effect: CapacityEffect
    capacity_reduction_pct: int = Field(ge=0, le=100)
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("start", "end")
    @classmethod
    def _as_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    def iso(self, value: datetime) -> str:
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    def to_doc(self) -> dict[str, Any]:
        """JSON-friendly dict (times as ISO strings ending in Z)."""
        out = self.model_dump(mode="json")
        out["start"], out["end"] = self.iso(self.start), self.iso(self.end)
        return out

    def to_event(self, station: str, confirmed_by: str | None = None) -> dict[str, Any]:
        """Payload for notam.parsed.v1 (the bus adds event_id and occurred_at)."""
        return {
            "notam_id": self.notam_id,
            "station": station,
            "runway": self.runway,
            "closure_start": self.iso(self.start),
            "closure_end": self.iso(self.end),
            "capacity_effect": self.capacity_effect.value,
            "confidence": self.confidence,
            "confirmed_by": confirmed_by,
        }


def llm_json_schema() -> dict[str, Any]:
    """JSON Schema passed to the model as the response format (OpenAI-compatible json_schema)."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "notam_id": {"type": "string"},
            "airport": {"type": "string", "pattern": "^[A-Z]{4}$"},
            "type": {"enum": [t.value for t in NotamType]},
            "runway": {"type": ["string", "null"]},
            "taxiway": {"type": ["string", "null"]},
            "start": {"type": "string", "description": "UTC, ISO 8601, from item B"},
            "end": {"type": "string", "description": "UTC, ISO 8601, from item C"},
            "end_estimated": {"type": "boolean"},
            "capacity_effect": {"enum": [c.value for c in CapacityEffect]},
            "capacity_reduction_pct": {"type": "integer", "minimum": 0, "maximum": 100},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": [
            "notam_id",
            "airport",
            "type",
            "runway",
            "taxiway",
            "start",
            "end",
            "end_estimated",
            "capacity_effect",
            "capacity_reduction_pct",
            "confidence",
        ],
    }
