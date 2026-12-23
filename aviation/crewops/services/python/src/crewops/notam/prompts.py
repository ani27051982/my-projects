"""Versioned prompts. The version id is part of the cache key, so a new prompt is never served old answers."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import re
from typing import Any

NOTAM_PROMPTS: dict[str, str] = {
    "notam-v1": (
        "[prompt notam-v1] You read one aviation NOTAM in ICAO format and return only a JSON object that follows "
        "the given JSON Schema, with no other text. Rules: airport is the ICAO code in item A. start is item B and "
        "end is item C, both as UTC ISO 8601 (YYMMDDHHMM means 20YY-MM-DDTHH:MM:00Z). end_estimated is true when "
        "item C ends with EST. type is one of RWY_CLOSED, ILS_US, TWY_CLOSED, AIRSPACE_RESTRICTION, OBST_LIGHTS_US, "
        "FUEL_UNAVAILABLE, AD_CLOSED or OTHER. runway is the closed runway pair written low end first (04L/22R), or "
        "the single runway end for an ILS outage; otherwise null. taxiway is the closed taxiway letter or null. "
        "capacity_effect and capacity_reduction_pct: AD_CLOSED is CLOSED 100; RWY_CLOSED is REDUCED 25; ILS_US is "
        "REDUCED 10; AIRSPACE_RESTRICTION is REDUCED 15; every other type is NONE 0. confidence is your probability "
        "(0 to 1) that every field is right; lower it when the text is unusual or a field is unclear."
    ),
}

BRIEFING_PROMPTS: dict[str, str] = {
    "briefing-v1": (
        "[prompt briefing-v1] You write a short operational briefing for the named audience (crew or dispatcher) "
        "using only the facts in the JSON fact sheet. Every number, time, flight number, airport code and crew id "
        "you write must appear in the fact sheet exactly as written there. Do not add advice, causes or numbers "
        "that are not in the facts. Plain text, at most 12 lines."
    ),
}

_PROMPT_ID = re.compile(r"^\[prompt ([a-z]+-v\d+)\]")


def prompt_id(messages: list[dict[str, str]]) -> str | None:
    """The prompt id written at the start of the system message, if any."""
    for message in messages:
        if message.get("role") == "system":
            found = _PROMPT_ID.match(message.get("content", ""))
            return found.group(1) if found else None
    return None


def notam_messages(text: str, version: str) -> list[dict[str, str]]:
    if version not in NOTAM_PROMPTS:
        raise KeyError(f"unknown NOTAM prompt version {version!r}")
    return [
        {"role": "system", "content": NOTAM_PROMPTS[version]},
        {"role": "user", "content": f"NOTAM:\n<<<\n{text.strip()}\n>>>"},
    ]


def notam_text(messages: list[dict[str, str]]) -> str:
    """The NOTAM text inside the user message built by notam_messages."""
    content = next(m["content"] for m in reversed(messages) if m.get("role") == "user")
    found = re.search(r"<<<\n(.*)\n>>>", content, re.S)
    return found.group(1) if found else content


def briefing_messages(facts: dict[str, Any], audience: str, version: str = "briefing-v1") -> list[dict[str, str]]:
    if version not in BRIEFING_PROMPTS:
        raise KeyError(f"unknown briefing prompt version {version!r}")
    body = json.dumps(facts, sort_keys=True)
    return [
        {"role": "system", "content": BRIEFING_PROMPTS[version]},
        {"role": "user", "content": f"AUDIENCE: {audience}\nFACTS:\n{body}"},
    ]


def briefing_request(messages: list[dict[str, str]]) -> tuple[str, dict[str, Any]]:
    """Audience and fact sheet from a user message built by briefing_messages."""
    content = next(m["content"] for m in reversed(messages) if m.get("role") == "user")
    head, _, body = content.partition("\nFACTS:\n")
    audience = head.removeprefix("AUDIENCE:").strip()
    return audience, json.loads(body)
