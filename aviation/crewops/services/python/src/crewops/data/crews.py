"""Synthetic crews: pairings built from a schedule, crew members, and each crew's 28-day history.

Pairings are one to four days long and start and end at a hub. A duty follows one tail where it
can and changes aircraft at the hub otherwise; a duty that ends at a spoke overnights there and
flies the same tail home the next morning. Captains and first officers are assigned to pairings
so that every duty passes crewops.common.rules against the crew's history, which is what makes the
cumulative 168-hour and 672-hour limits matter. About 10% of crew members are reserves at the hubs.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from crewops.common.rules import Duty, Leg, RuleSet
from crewops.data import airports
from crewops.data.network_sim import Network

CAPTAIN = "CAPTAIN"
FIRST_OFFICER = "FIRST_OFFICER"
RANKS = (CAPTAIN, FIRST_OFFICER)
MIN_REST_MARGIN = timedelta(hours=1)


@dataclass(frozen=True)
class CrewMember:
    crew_id: str
    base: str
    rank: str
    is_reserve: bool = False


@dataclass
class Pairing:
    pairing_id: str
    base: str
    duties: list[tuple[str, ...]] = field(default_factory=list)
    dates: list[date] = field(default_factory=list)
    deadhead: frozenset[str] = frozenset()
    complete: bool = True

    @property
    def leg_ids(self) -> list[str]:
        return [leg for duty in self.duties for leg in duty]

    @property
    def days(self) -> int:
        return len(self.duties)


@dataclass(frozen=True)
class DutyRef:
    crew_id: str
    pairing_id: str
    index: int
    service_date: date
    leg_ids: tuple[str, ...]


@dataclass(frozen=True)
class CrewConfig:
    seed: int = 11
    history_days: int = 28
    reserve_share: float = 0.10
    min_connect: int = 45
    max_connect: int = 150
    pairing_days_weights: tuple[float, ...] = (0.35, 0.3, 0.2, 0.15)
    buffer_bands: tuple[tuple[float, float, float], ...] = ((0.25, 0.0, 0.75), (0.5, 0.75, 2.5), (0.25, 2.5, 4.0))
    max_pairing_days: int = 4


@dataclass
class CrewWorld:
    rules: RuleSet
    legs: pd.DataFrame
    crews: dict[str, CrewMember]
    pairings: dict[str, Pairing]
    rosters: dict[str, list[str]]
    history: dict[str, list[Duty]]
    leg_objs: dict[str, Leg]
    start: date
    hubs: tuple[str, ...]

    # Look-ups -------------------------------------------------------------------------------------
    def leg(self, leg_id: str, deadhead: bool = False) -> Leg:
        base = self.leg_objs[leg_id]
        return base if base.deadhead == deadhead else Leg(base.dep, base.arr, deadhead, base.leg_id)

    def duty(self, leg_ids: tuple[str, ...] | list[str], deadhead: frozenset[str] | set[str] = frozenset()) -> Duty:
        return self.rules.duty([self.leg(x, x in deadhead) for x in leg_ids])

    def crew_on(self, pairing_id: str) -> dict[str, str]:
        out = {}
        for crew_id, plist in self.rosters.items():
            if pairing_id in plist:
                out[self.crews[crew_id].rank] = crew_id
        return out

    def duty_refs(self, crew_id: str) -> list[DutyRef]:
        refs = []
        for pid in self.rosters.get(crew_id, []):
            p = self.pairings[pid]
            for i, (legs, day) in enumerate(zip(p.duties, p.dates, strict=True)):
                refs.append(DutyRef(crew_id, pid, i, day, legs))
        return sorted(refs, key=lambda r: self.leg_objs[r.leg_ids[0]].dep)

    def duties_on(self, day: date) -> list[DutyRef]:
        """Every flying crew member's duty on a service date."""
        out = []
        for crew_id in self.rosters:
            out.extend(r for r in self.duty_refs(crew_id) if r.service_date == day)
        return sorted(out, key=lambda r: r.crew_id)

    def planned_duties(self, crew_id: str) -> list[Duty]:
        return [self.duty(r.leg_ids, self.pairings[r.pairing_id].deadhead) for r in self.duty_refs(crew_id)]

    def reserves(self, base: str | None = None, rank: str | None = None) -> list[str]:
        return sorted(
            c.crew_id
            for c in self.crews.values()
            if c.is_reserve and (base is None or c.base == base) and (rank is None or c.rank == rank)
        )


def verify(world: CrewWorld) -> list[tuple[str, str, list[str]]]:
    """Check every planned duty of every crew with RuleSet.check; returns (crew, pairing, codes) failures."""
    failures = []
    for crew_id in world.crews:
        hist = list(world.history.get(crew_id, []))
        refs = world.duty_refs(crew_id)
        for ref in refs:
            duty = world.duty(ref.leg_ids, world.pairings[ref.pairing_id].deadhead)
            verdict = world.rules.check(hist, duty)
            if hist and duty.report < max(d.release for d in hist):
                failures.append((crew_id, ref.pairing_id, ["OVERLAP"]))
            elif not verdict.legal:
                failures.append((crew_id, ref.pairing_id, verdict.codes))
            hist.append(duty)
    return failures


# Building ---------------------------------------------------------------------------------------
@dataclass
class _Chunk:
    tail: str
    legs: tuple[str, ...]
    kind: str  # inbound | round | overnight
    dep: datetime
    arr: datetime
    prev: _Chunk | None = None
    next: _Chunk | None = None
    taken: bool = False


@dataclass
class _OpenDuty:
    pairing_id: str
    legs: list[str]
    buffer: float
    last: _Chunk


def leg_objects(legs: pd.DataFrame) -> dict[str, Leg]:
    out = {}
    for r in legs.itertuples(index=False):
        dep = pd.Timestamp(r.sched_dep).tz_convert(airports.tz(r.origin)).to_pydatetime()
        arr = pd.Timestamp(r.sched_arr).tz_convert(airports.tz(r.dest)).to_pydatetime()
        out[r.leg_id] = Leg(dep, arr, False, r.leg_id)
    return out


class _Builder:
    def __init__(self, network: Network, rules: RuleSet, config: CrewConfig) -> None:
        self.network = network
        self.rules = rules
        self.config = config
        self.rng = np.random.default_rng([config.seed, network.config.seed])
        self.legs = network.legs
        self.leg_objs = leg_objects(self.legs)
        self.hub_of = dict(zip(network.tails["tail_no"], network.tails["hub"], strict=True))
        self.pairings: dict[str, Pairing] = {}
        self.target: dict[str, int] = {}
        self.release: dict[str, datetime] = {}

    def duty(self, leg_ids: list[str] | tuple[str, ...]) -> Duty:
        return self.rules.duty([self.leg_objs[x] for x in leg_ids])

    def fits(self, leg_ids: list[str] | tuple[str, ...], buffer: float) -> bool:
        d = self.duty(leg_ids)
        return (
            d.fdp_hours <= self.rules.fdp_limit(d) - buffer + 1e-9
            and d.flight_hours <= self.rules.flight_time_limit(d) - 0.25 + 1e-9
            and d.segments <= 7
        )

    def draw_buffer(self) -> float:
        bands = self.config.buffer_bands
        k = int(self.rng.choice(len(bands), p=[b[0] for b in bands]))
        return float(self.rng.uniform(bands[k][1], bands[k][2]))

    def new_pairing(self, base: str) -> str:
        pid = f"P-{len(self.pairings) + 1:04d}"
        self.pairings[pid] = Pairing(pid, base)
        w = np.array(self.config.pairing_days_weights)
        self.target[pid] = int(self.rng.choice(len(w), p=w / w.sum())) + 1
        return pid

    def chunks(self, day: date) -> dict[str, list[_Chunk]]:
        by_hub: dict[str, list[_Chunk]] = defaultdict(list)
        today = self.legs[self.legs["service_date"] == day]
        for tail, grp in today.groupby("tail_no", sort=True):
            hub = self.hub_of[tail]
            rows = list(grp.sort_values("sched_dep").itertuples(index=False))
            out: list[_Chunk] = []
            i = 0
            while i < len(rows):
                r = rows[i]
                if r.origin != hub:
                    group, kind = [r], "inbound"
                elif i + 1 < len(rows) and rows[i + 1].dest == hub:
                    group, kind = [r, rows[i + 1]], "round"
                else:
                    group, kind = [r], "overnight"
                i += len(group)
                ch = _Chunk(
                    tail,
                    tuple(g.leg_id for g in group),
                    kind,
                    group[0].sched_dep.to_pydatetime(),
                    group[-1].sched_arr.to_pydatetime(),
                )
                if out:
                    ch.prev, out[-1].next = out[-1], ch
                out.append(ch)
            by_hub[hub].extend(out)
        return by_hub

    def build_pairings(self) -> None:
        days = sorted(self.legs["service_date"].unique())
        layover: dict[str, str] = {}
        resting: dict[str, list[str]] = defaultdict(list)
        cfg = self.config
        for d, day in enumerate(days):
            last_day = d == len(days) - 1
            new_layover: dict[str, str] = {}
            new_resting: dict[str, list[str]] = defaultdict(list)
            for hub, chunks in sorted(self.chunks(day).items()):
                chunks.sort(key=lambda c: (c.dep, c.tail))
                open_duties: list[_OpenDuty] = []
                for ch in chunks:
                    if ch.kind == "inbound":
                        pid = layover.pop(ch.tail, None) or self.new_pairing(hub)
                        open_duties.append(self.start(pid, ch, day))
                        continue
                    best = None
                    for od in open_duties:
                        if od.last.kind == "overnight":
                            continue
                        same = od.last is ch.prev
                        conn = (ch.dep - od.last.arr).total_seconds() / 60
                        if not same and not (cfg.min_connect <= conn <= cfg.max_connect):
                            continue
                        if not same and self.reserved(od):
                            continue
                        if ch.kind == "overnight" and self.pairings[od.pairing_id].days + 1 >= cfg.max_pairing_days:
                            continue
                        if not self.fits([*od.legs, *ch.legs], od.buffer):
                            continue
                        key = (0 if same else 1, conn)
                        if best is None or key < best[0]:
                            best = (key, od)
                    if best is not None:
                        od = best[1]
                        od.legs.extend(ch.legs)
                        od.last = ch
                        ch.taken = True
                    else:
                        pid = self.pick_resting(resting[hub], ch) or self.new_pairing(hub)
                        open_duties.append(self.start(pid, ch, day))
                for od in open_duties:
                    p = self.pairings[od.pairing_id]
                    p.duties.append(tuple(od.legs))
                    p.dates.append(day)
                    self.release[od.pairing_id] = self.duty(od.legs).release
                    if od.last.kind == "overnight":
                        if last_day:
                            p.complete = False
                        else:
                            new_layover[od.last.tail] = od.pairing_id
                    elif p.days < self.target[od.pairing_id] and not last_day:
                        new_resting[hub].append(od.pairing_id)
            layover, resting = new_layover, new_resting

    def reserved(self, od: _OpenDuty) -> bool:
        nxt = od.last.next
        if nxt is None or nxt.taken:
            return False
        if (nxt.dep - od.last.arr).total_seconds() / 60 > self.config.max_connect:
            return False
        return self.fits([*od.legs, *nxt.legs], od.buffer)

    def pick_resting(self, candidates: list[str], ch: _Chunk) -> str | None:
        report = ch.dep - self.rules.report_before
        for pid in sorted(candidates, key=lambda p: self.release[p]):
            p = self.pairings[pid]
            if ch.kind == "overnight" and p.days + 1 >= self.config.max_pairing_days:
                continue
            if self.release[pid] + timedelta(hours=10) + MIN_REST_MARGIN <= report:
                candidates.remove(pid)
                return pid
        return None

    def start(self, pid: str, ch: _Chunk, day: date) -> _OpenDuty:
        buffer = self.draw_buffer()
        if not self.fits(ch.legs, buffer):
            buffer = 0.0
            if not self.fits(ch.legs, 0.0):
                raise ValueError(f"chunk {ch.legs} cannot be flown legally by one crew")
        ch.taken = True
        return _OpenDuty(pid, list(ch.legs), buffer, ch)

    # Crew members ---------------------------------------------------------------------------------
    def history(self, crew_id: str, base: str, intensity: float) -> list[Duty]:
        """A legal 28-day history ending the day before the horizon."""
        zone = airports.tz(base)
        start = self.network.config.start
        out: list[Duty] = []
        on = self.rng.random() < 0.5
        left = int(self.rng.integers(1, 5))
        for back in range(self.config.history_days, 0, -1):
            day = start - timedelta(days=back)
            left -= 1
            if left <= 0:
                on = not on
                left = int(self.rng.integers(2, 6)) if on else int(self.rng.integers(2, 5))
            if not on or self.rng.random() > 0.55 + 0.4 * intensity:
                continue
            report = datetime.combine(day, time(5, 0), zone) + timedelta(minutes=15 * int(self.rng.integers(0, 33)))
            n = int(self.rng.integers(2, 5))
            fdp = min(5.0 + 5.0 * intensity + float(self.rng.uniform(0, 1.5)), 11.5)
            ft = fdp * float(self.rng.uniform(0.5, 0.65))
            gap = (fdp - 1.0 - ft) / (n - 1)
            if gap < 0.5:
                continue
            legs, t = [], report + timedelta(hours=1)
            for j in range(n):
                arr = t + timedelta(hours=ft / n)
                legs.append(Leg(t, arr, False, f"H-{crew_id}-{back}-{j}"))
                t = arr + timedelta(hours=gap)
            duty = self.rules.duty(legs)
            if self.rules.check(out, duty).legal:
                out.append(duty)
        return out

    def legal_for(self, hist: list[Duty], duties: list[Duty]) -> bool:
        h = list(hist)
        for duty in duties:
            if h and duty.report < max(d.release for d in h) + timedelta(hours=10):
                return False
            if not self.rules.check(h, duty).legal:
                return False
            h.append(duty)
        return True

    def assign(self) -> tuple[dict[str, CrewMember], dict[str, list[str]], dict[str, list[Duty]]]:
        crews: dict[str, CrewMember] = {}
        rosters: dict[str, list[str]] = {}
        history: dict[str, list[Duty]] = {}
        flown: dict[str, list[Duty]] = {}
        last_date: dict[str, date] = {}
        pool: dict[tuple[str, str], list[str]] = defaultdict(list)
        order = sorted(self.pairings.values(), key=lambda p: (self.duty(p.duties[0]).report, p.pairing_id))
        for p in order:
            duties = [self.duty(x) for x in p.duties]
            for rank in RANKS:
                chosen = None
                cands = pool[(p.base, rank)]
                ranked = sorted(
                    cands,
                    key=lambda c: (
                        flown[c][-1].release if flown[c] else datetime.min.replace(tzinfo=duties[0].report.tzinfo)
                    ),
                    reverse=True,
                )
                for c in ranked:
                    gap = 1 if len(rosters[c]) and self.pairings[rosters[c][-1]].days >= 3 else 0
                    if c in last_date and last_date[c] + timedelta(days=gap) >= p.dates[0]:
                        continue
                    if self.legal_for(history[c] + flown[c], duties):
                        chosen = c
                        break
                if chosen is None:
                    chosen = f"C-{len([x for x in crews.values() if not x.is_reserve]) + 1:04d}"
                    crews[chosen] = CrewMember(chosen, p.base, rank)
                    intensity = float(self.rng.beta(2, 3))
                    for _ in range(5):
                        history[chosen] = self.history(chosen, p.base, intensity)
                        if self.legal_for(history[chosen], duties):
                            break
                        intensity *= 0.5
                    else:
                        history[chosen] = []
                    rosters[chosen], flown[chosen] = [], []
                    cands.append(chosen)
                rosters[chosen].append(p.pairing_id)
                flown[chosen].extend(duties)
                last_date[chosen] = p.dates[-1]
        counts: dict[tuple[str, str], int] = defaultdict(int)
        for c in crews.values():
            counts[(c.base, c.rank)] += 1
        k = 0
        share = self.config.reserve_share
        for (base, rank), n in sorted(counts.items()):
            for _ in range(max(2, math.ceil(n * share / (1 - share)))):
                k += 1
                rid = f"R-{k:03d}"
                crews[rid] = CrewMember(rid, base, rank, True)
                history[rid] = self.history(rid, base, float(self.rng.beta(2, 3)) * 0.6)
                rosters[rid] = []
        return crews, rosters, history


def build_world(network: Network, rules: RuleSet | None = None, config: CrewConfig | None = None) -> CrewWorld:
    rules = rules or RuleSet.load()
    builder = _Builder(network, rules, config or CrewConfig())
    builder.build_pairings()
    crews, rosters, history = builder.assign()
    return CrewWorld(
        rules,
        network.legs,
        crews,
        builder.pairings,
        rosters,
        history,
        builder.leg_objs,
        network.config.start,
        network.config.hubs,
    )


def summary(world: CrewWorld) -> dict:
    flying = [c for c in world.crews.values() if not c.is_reserve]
    lengths = pd.Series([p.days for p in world.pairings.values()]).value_counts().sort_index()
    return {
        "crew_members": len(world.crews),
        "flying": len(flying),
        "reserves": len(world.crews) - len(flying),
        "pairings": len(world.pairings),
        "pairing_days": {int(k): int(v) for k, v in lengths.items()},
        "duties": sum(p.days for p in world.pairings.values()),
    }
