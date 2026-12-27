"""Replays a day's legs as flight.status.v1 events and weather as wx.observation.v1, in time order.

Each leg yields a SCHEDULED event six hours before departure (the longest forecast horizon, so a snapshot
holds every leg it should forecast), then DEPARTED and ARRIVED at its actual times, or CANCELLED when it
has no actual departure. The replay clock runs at a speed
factor (60 means one simulated hour per real minute; 0 means as fast as possible) and resumes from
the offset it reached after a stop.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pandas as pd

from crewops.common.bus import Bus, DeliveryError
from crewops.data.network_sim import HORIZONS
from crewops.ingest import metar

log = logging.getLogger(__name__)
FLIGHT_TOPIC = "flight.status.v1"
WX_TOPIC = "wx.observation.v1"
STATUSES = ("SCHEDULED", "DEPARTED", "ARRIVED", "CANCELLED")
ANNOUNCE = timedelta(minutes=max(HORIZONS))
RETRY_S = 2.0  # pause before an event the broker did not take is sent again


@dataclass(frozen=True, order=True)
class ReplayEvent:
    at: pd.Timestamp
    seq: int
    topic: str = field(compare=False)
    key: str = field(compare=False)
    payload: dict[str, Any] = field(compare=False)


def _iso(ts: Any) -> str | None:
    return None if ts is None or pd.isna(ts) else pd.Timestamp(ts).isoformat()


def _num(v: Any) -> float | None:
    return None if v is None or pd.isna(v) else float(v)


def flight_events(legs: pd.DataFrame, announce: timedelta = ANNOUNCE) -> list[ReplayEvent]:
    out: list[ReplayEvent] = []

    def add(base: dict[str, Any], at: pd.Timestamp, status: str, **extra: Any) -> None:
        payload = {**base, **extra, "status": status, "event_id": f"{base['leg_id']}:{status}", "occurred_at": _iso(at)}
        out.append(ReplayEvent(pd.Timestamp(at), len(out), FLIGHT_TOPIC, base["leg_id"], payload))

    for r in legs.itertuples(index=False):
        base = {
            "leg_id": r.leg_id,
            "tail_no": r.tail_no,
            "flight_no": r.flight_no,
            "origin": r.origin,
            "dest": r.dest,
            "sched_dep": _iso(r.sched_dep),
            "sched_arr": _iso(r.sched_arr),
        }
        add(
            base,
            r.sched_dep - announce,
            "SCHEDULED",
            est_dep=_iso(r.sched_dep),
            est_arr=_iso(r.sched_arr),
            act_dep=None,
            act_arr=None,
        )
        if pd.isna(r.act_dep):
            add(base, r.sched_dep - timedelta(minutes=30), "CANCELLED", act_dep=None, act_arr=None)
            continue
        delay = timedelta(minutes=float(r.dep_delay)) if not pd.isna(r.dep_delay) else r.act_dep - r.sched_dep
        add(
            base,
            r.act_dep,
            "DEPARTED",
            est_dep=_iso(r.act_dep),
            est_arr=_iso(r.sched_arr + delay),
            act_dep=_iso(r.act_dep),
            act_arr=None,
        )
        add(
            base,
            r.act_arr,
            "ARRIVED",
            est_dep=_iso(r.act_dep),
            est_arr=_iso(r.act_arr),
            act_dep=_iso(r.act_dep),
            act_arr=_iso(r.act_arr),
        )
    return out


def weather_events(obs: pd.DataFrame, start_seq: int = 0) -> list[ReplayEvent]:
    out = []
    for k, r in enumerate(obs.itertuples(index=False)):
        at = pd.Timestamp(r.observed_at)
        fields = {
            "temp_c": _num(r.temp_c),
            "wind_kt": _num(r.wind_kt),
            "gust_kt": _num(r.gust_kt),
            "visibility_mi": _num(r.visibility_mi),
            "precip_in": _num(r.precip_in),
        }
        payload = {
            "event_id": f"{r.station}:{at:%Y%m%dT%H%M}",
            "occurred_at": at.isoformat(),
            "station": r.station,
            "observed_at": at.isoformat(),
            **fields,
            "raw": metar.encode(r.station, at, **fields),
        }
        out.append(ReplayEvent(at, start_seq + k, WX_TOPIC, str(r.station), payload))
    return out


def timeline(legs: pd.DataFrame, obs: pd.DataFrame | None = None) -> list[ReplayEvent]:
    events = flight_events(legs)
    if obs is not None and len(obs):
        events += weather_events(obs, start_seq=len(events))
    return sorted(events)


class Replayer:
    def __init__(
        self, bus: Bus, events: list[ReplayEvent], speed: float = 60.0, sleep: Callable[[float], None] | None = None
    ) -> None:
        self.bus = bus
        self.events = events
        self.speed = speed
        self.offset = 0
        self.state = "IDLE"
        self._stop = threading.Event()
        self._sleep = sleep

    def wait(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if self._sleep is not None:
            self._sleep(seconds)
        else:
            self._stop.wait(seconds)

    def run(self, start: int | None = None) -> int:
        """Publish from the offset (or start) to the end or until stopped; returns events published."""
        if start is not None:
            self.offset = start
        self._stop.clear()
        self.state = "RUNNING"
        published = 0
        prev = self.events[self.offset].at if self.offset < len(self.events) else None
        while self.offset < len(self.events):
            if self._stop.is_set():
                self.state = "STOPPED"
                return published
            ev = self.events[self.offset]
            if self.speed > 0 and prev is not None:
                self.wait((ev.at - prev).total_seconds() / self.speed)
                if self._stop.is_set():
                    self.state = "STOPPED"
                    return published
            prev = ev.at
            try:
                self.bus.publish(ev.topic, ev.key, ev.payload)
            except DeliveryError as exc:
                log.warning("replay event %d is sent again in %gs: %s", self.offset, RETRY_S, exc)
                self.wait(RETRY_S)
                continue
            self.offset += 1
            published += 1
        self.state = "DONE"
        return published

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict[str, Any]:
        at = self.events[self.offset - 1].at.isoformat() if self.offset else None
        return {
            "state": self.state,
            "offset": self.offset,
            "total": len(self.events),
            "sim_time": at,
            "speed": self.speed,
        }
