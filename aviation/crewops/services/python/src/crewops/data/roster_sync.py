"""Keeps the in-memory crew world of the risk engine and the solver in step with roster-service.

Both services plan with the simulated airline (SIM_SEED), which roster-service also holds once `crewops roster
seed` has run. When a controller approves a plan, roster-service changes its roster and announces it on
roster.changed.v1; RosterSync applies the same changes to the world, so the next risk run and the next plan start
from the roster as it now is (otherwise a second plan for the same crews would name seats they no longer hold).

Each replica reads roster.changed.v1 in a consumer group of its own from the start of the topic, so a restarted
replica replays every approved change onto the freshly built world. Changes are applied under the engine's lock
(risk runs and solves take the same lock), once per option id and in the order of their roster version: a change
that arrives after a later one makes the world be built again from the first roster. A change that names a seat
its crew does not hold yet, while an earlier version is still missing, waits for that version. A change that does
not fit is left out, and the others stay.

The solver asks `wait_for` before it plans, so a plan is never made on an older roster than the request names.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

from crewops.common import contracts
from crewops.data.crews import CrewWorld

log = logging.getLogger(__name__)
TOPIC = "roster.changed.v1"
FIRST_CHANGE = 2  # `crewops roster seed` starts the roster at version 1, and every approval adds one


def engine_lock(engine: Any) -> threading.RLock:
    """The lock shared by risk runs, solves and roster changes on one engine (made on first use)."""
    lock = getattr(engine, "lock", None)
    if lock is None:
        lock = threading.RLock()
        engine.lock = lock
    return lock


def _move(world: CrewWorld, crew: str, from_pid: str, to_pid: str | None) -> None:
    pairings = world.rosters.setdefault(crew, [])
    if from_pid not in pairings:
        raise ValueError(f"{crew} does not hold {from_pid}")
    pairings.remove(from_pid)
    if to_pid is not None:
        pairings.append(to_pid)


def apply_change(world: CrewWorld, change: dict[str, Any]) -> set[str]:
    """Apply one roster change (as in roster.changed.v1) to the world; returns the crews it touched."""
    kind, pid = change.get("type"), change.get("pairing_id")
    crew, other = change.get("crew_id"), change.get("other_crew_id")
    if kind == "RESERVE":
        _move(world, str(crew), str(pid), None)
        world.rosters.setdefault(str(other), []).append(str(pid))
        return {str(crew), str(other)}
    if kind == "SWAP":
        other_pid = str(change.get("other_pairing_id"))
        _move(world, str(crew), str(pid), other_pid)
        _move(world, str(other), other_pid, str(pid))
        return {str(crew), str(other)}
    if kind == "CANCEL":
        pairing, leg = world.pairings[str(pid)], str(change.get("leg_id"))
        kept = [
            (tuple(x for x in duty if x != leg), day) for duty, day in zip(pairing.duties, pairing.dates, strict=True)
        ]
        kept = [(duty, day) for duty, day in kept if duty]
        pairing.duties, pairing.dates = [d for d, _ in kept], [day for _, day in kept]
        return set(world.crew_on(str(pid)).values())
    if kind == "DEADHEAD":
        pairing, leg = world.pairings[str(pid)], str(change.get("leg_id"))
        dep = world.leg_objs[leg].dep
        day = world.legs.set_index("leg_id").loc[leg, "service_date"]
        if day in pairing.dates:
            k = pairing.dates.index(day)
            pairing.duties[k] = tuple(sorted({*pairing.duties[k], leg}, key=lambda x: world.leg_objs[x].dep))
        else:
            at = sum(1 for d in pairing.duties if world.leg_objs[d[0]].dep < dep)
            pairing.duties.insert(at, (leg,))
            pairing.dates.insert(at, day)
        pairing.deadhead = frozenset({*pairing.deadhead, leg})
        return {str(crew)} if crew else set(world.crew_on(str(pid)).values())
    raise ValueError(f"unknown roster change type {kind!r}")


@dataclass
class _Roster:
    """A copy of the parts of the world that roster changes touch."""

    rosters: dict[str, list[str]]
    pairings: dict[str, tuple[list[tuple[str, ...]], list[date], frozenset[str]]]

    @classmethod
    def of(cls, world: CrewWorld) -> _Roster:
        return cls(
            {crew: list(held) for crew, held in world.rosters.items()},
            {pid: (list(p.duties), list(p.dates), p.deadhead) for pid, p in world.pairings.items()},
        )

    def restore(self, world: CrewWorld) -> None:
        world.rosters.clear()
        world.rosters.update({crew: list(held) for crew, held in self.rosters.items()})
        for pid, (duties, dates, deadhead) in self.pairings.items():
            pairing = world.pairings[pid]
            pairing.duties, pairing.dates, pairing.deadhead = list(duties), list(dates), deadhead


class RosterSync:
    """roster.changed.v1 handler for an engine's world: applies each option's changes once, in version order, then
    drops the engine's cached duty specs so the next run sees the new roster."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.lock = engine_lock(engine)
        self._first = _Roster.of(engine.world)
        self._events: list[dict[str, Any]] = []  # every change seen, by roster version
        self.applied: dict[str, set[str]] = {}  # option id -> the crews it touched
        self.roster_version: int | None = None

    def handle(self, topic: str, event: dict[str, Any]) -> set[str]:
        """The crews the change touched; empty for a repeat and for a change that waits for an earlier one."""
        contracts.validate(TOPIC, event)
        option, version = str(event["option_id"]), int(event["roster_version"])
        with self.lock:
            if any(str(e["option_id"]) == option for e in self._events):
                return set()
            late = bool(self._events) and version < int(self._events[-1]["roster_version"])
            self._events.append(event)
            self._events.sort(key=lambda e: int(e["roster_version"]))
            todo = [event]
            if late or self._waiting(but=option):
                self._first.restore(self.engine.world)
                self.applied.clear()
                todo = list(self._events)
            misfits: list[Exception] = []
            for change in todo:
                try:
                    self._apply(change)
                except (ValueError, KeyError) as exc:
                    misfits.append(exc)
            specs = getattr(self.engine, "_specs", None)
            if isinstance(specs, dict):
                specs.clear()
            versions = [int(e["roster_version"]) for e in self._events if str(e["option_id"]) in self.applied]
            self.roster_version = max([*versions, self.roster_version or 0]) or None
            if misfits:
                raise misfits[0]
        touched = self.applied.get(option, set())
        log.info(
            "roster version %s applied to the world: option %s, crews %s", self.roster_version, option, sorted(touched)
        )
        return touched

    def wait_for(self, version: int, timeout_s: float) -> bool:
        """True once the world holds this roster version or a later one; False when it does not in that time. Do not
        hold the engine's lock meanwhile: the change needs it."""
        deadline = time.monotonic() + timeout_s
        while (self.roster_version or FIRST_CHANGE - 1) < version:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def _waiting(self, but: str = "") -> list[str]:
        ids = [str(e["option_id"]) for e in self._events]
        return [o for o in ids if o not in self.applied and o != but]

    def _apply(self, event: dict[str, Any]) -> None:
        """All of one option's changes or none. A change that does not fit raises when every earlier version is
        known, and waits otherwise."""
        option, version = str(event["option_id"]), int(event["roster_version"])
        before = _Roster.of(self.engine.world)
        touched: set[str] = set()
        try:
            for change in event.get("changes") or []:
                touched |= apply_change(self.engine.world, change)
        except (ValueError, KeyError) as exc:
            before.restore(self.engine.world)
            known = {int(e["roster_version"]) for e in self._events}
            if all(v in known for v in range(FIRST_CHANGE, version)):
                self._events.remove(event)
                raise
            log.warning("roster version %d (option %s) waits for an earlier change: %s", version, option, exc)
            return
        self.applied[option] = touched

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"roster_version": self.roster_version, "options_applied": len(self.applied)}
        waiting = self._waiting()
        return {**out, "waiting": len(waiting)} if waiting else out
