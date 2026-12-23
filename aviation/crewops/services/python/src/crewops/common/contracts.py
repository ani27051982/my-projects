"""Validates event payloads against the JSON Schemas in contracts/events."""

# Author: Animesh Kumar Dubey
import json
from functools import cache
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from crewops.common.paths import contracts_dir


@cache
def validator(topic: str) -> Draft202012Validator:
    schema = json.loads((contracts_dir() / "events" / f"{topic}.json").read_text())
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate(topic: str, payload: dict[str, Any]) -> None:
    """Raise jsonschema.ValidationError if the payload breaks the topic's contract."""
    validator(topic).validate(payload)


def topics() -> list[str]:
    return sorted(p.stem for p in (contracts_dir() / "events").glob("*.json"))
