"""Keeps the in-memory crew world of the risk engine and the solver in step with roster-service.

Both services plan with the simulated airline (SIM_SEED), which roster-service also holds once `crewops roster
seed` has run. When a controller approves a plan, roster-service changes its roster and announces it on
roster.changed.v1; RosterSync applies the same changes to the world, so the next risk run and the next plan start
from the roster as it now is (otherwise a second plan for the same crews would name seats they no longer hold).

Each replica reads roster.changed.v1 in a consumer group of its own from the start of the topic, so a restarted
replica replays every approved change onto the freshly built world. Changes are applied under the engine's lock
(risk runs and solves take the same lock), once per option id.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import threading
from typing import Any

from crewops.common import contracts
from crewops.data.crews import CrewWorld

log = logging.getLogger(__name__)
TOPIC = "roster.changed.v1"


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
        kept = [(tuple(x for x in duty if x != leg), day) for duty, day in zip(pairing.duties, pairing.dates,
                                                                               strict=True)]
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


class RosterSync:
    """roster.changed.v1 handler for an engine's world: applies each option's changes once, then drops the
    engine's cached duty specs so the next run sees the new roster."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.lock = engine_lock(engine)
        self.applied: set[str] = set()
        self.roster_version: int | None = None

    def handle(self, topic: str, event: dict[str, Any]) -> set[str]:
        contracts.validate(TOPIC, event)
        option = str(event["option_id"])
        with self.lock:
            if option in self.applied:
                return set()
            touched: set[str] = set()
            try:
                for change in event.get("changes") or []:
                    touched |= apply_change(self.engine.world, change)
            finally:  # even a partly applied option changed the world: rebuild the specs
                specs = getattr(self.engine, "_specs", None)
                if isinstance(specs, dict):
                    specs.clear()
            self.applied.add(option)
            self.roster_version = int(event["roster_version"])
        log.info("roster version %s applied to the world: option %s, crews %s", self.roster_version, option,
                 sorted(touched))
        return touched

    def status(self) -> dict[str, Any]:
        return {"roster_version": self.roster_version, "options_applied": len(self.applied)}
