# Author: Animesh Kumar Dubey
"""Structured inputs for briefing tests, shaped like the risk, options, NOTAM and weather events."""

from datetime import UTC, datetime

RISK = {
    "occurred_at": "2026-12-23T12:00:00+00:00",
    "run_id": "r1",
    "threshold": 0.3,
    "items": [
        {
            "risk_id": "k1",
            "crew_id": "CR0042",
            "type": "DUTY_BREACH",
            "probability": 0.42,
            "pairing_id": "P-1001",
            "leg_ids": ["AA123-JFK-20261223T1400", "AA456-ORD-20261223T1900"],
            "cluster_id": "c1",
        },
        {
            "risk_id": "k2",
            "crew_id": "CR0077",
            "type": "MISSED_CONNECTION",
            "probability": 0.61,
            "pairing_id": "P-1002",
            "cluster_id": "c1",
        },
    ],
}
OPTIONS = {
    "occurred_at": "2026-12-23T11:59:00+00:00",
    "roster_version": 1,
    "scenario_id": "s1",
    "status": "OPTIMAL",
    "options": [
        {
            "option_id": "opt-2",
            "rank": 2,
            "cost": 2400.5,
            "robustness": 0.7,
            "crews_changed": 1,
            "changes": [{"type": "CANCEL", "leg_id": "AA456-ORD-20261223T1900"}],
        },
        {
            "option_id": "opt-1",
            "rank": 1,
            "cost": 1250.0,
            "robustness": 0.81,
            "crews_changed": 2,
            "changes": [
                {"type": "SWAP", "crew_id": "CR0042", "other_crew_id": "CR0091", "pairing_id": "P-1001"},
                {"type": "RESERVE", "crew_id": "CR0077", "other_crew_id": "R-17", "pairing_id": "P-1002"},
                {"type": "DEADHEAD", "crew_id": "CR0042", "leg_id": "B61234-BOS-20261223T2100"},
                {"type": "DEADHEAD", "crew_id": "CR0091"},
            ],
        },
    ],
}
NOTAMS = [
    {
        "notam_id": "A1234/26",
        "station": "JFK",
        "runway": "04L/22R",
        "closure_start": "2026-12-23T14:00:00Z",
        "closure_end": "2026-12-23T20:00:00Z",
        "capacity_effect": "REDUCED",
        "confidence": 0.95,
    },
    {
        "notam_id": "C3001/26",
        "station": "KBOS",
        "runway": None,
        "closure_start": "2026-12-23T06:00:00Z",
        "closure_end": "2026-12-24T06:00:00Z",
        "capacity_effect": "NONE",
        "confidence": 0.9,
    },
]
WEATHER = [
    {"station": "JFK", "observed_at": "2026-12-23T13:51:00Z", "wind_kt": 22, "gust_kt": 35, "visibility_mi": 2.5},
    {"station": "ORD", "observed_at": "2026-12-23T13:51:00Z"},
]
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
