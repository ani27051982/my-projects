"""RuleCompiler: turns the duty rules into the set of legal crew-to-pairing choices.

CP-SAT never sees an illegal choice. For every crew in scope and every pairing variant (the
pairing as planned, or with its last one or two round trips cancelled, with a deadhead leg when
the crew has to be positioned first), the compiler rebuilds the crew's whole schedule and runs
crewops.common.rules.RuleSet.check on every duty twice: at scheduled times, and with today's duty
at the projected (p50, propagated) delays with the report kept at its scheduled time. A choice is
legal only if both pass. Each legal choice also gets its breach probability over the Monte Carlo
delay paths, which becomes the risk penalty and the plan's robustness.

With the clock (`now_s`, the time of the forecast) nothing that has already left is offered: no leg that has
departed is cancelled, and no crew takes over a duty that has begun or that is closer than the call-out time.

Both roster stores (this world and roster-service) keep an assignment for a whole pairing and a deadhead leg with
the pairing. So a crew is never moved onto or off a pairing that began on an earlier day (yesterday's flown hours
would move with it), and a deadhead must leave the pairing's other pilot legal too (`Compiled.clashes`).
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from crewops.common.rules import Duty
from crewops.data.crews import CrewWorld
from crewops.risk.engine import DelayPaths, RiskEngine
from crewops.risk.scorer import delayed_duty, make_spec

COSTS = {"KEEP": 0, "SWAP": 100, "RESERVE": 150, "DEADHEAD": 60, "CANCEL_LEG": 400}
RISK_WEIGHT = 1000
POSITION = "POSITION"
MIN_DEADHEAD_CONNECT_S = 45 * 60
CALLOUT_S = {"SWAP": 60 * 60, "RESERVE": 90 * 60}


@dataclass(frozen=True)
class Variant:
    name: str
    today: tuple[str, ...]
    cancelled: tuple[str, ...] = ()


@dataclass
class PairingScope:
    pairing_id: str
    base: str
    today_index: int
    future: list[tuple[str, ...]]
    variants: list[Variant]
    original: dict[str, str]
    affected: bool
    departed: frozenset[str] = frozenset()  # today's legs that have left; nothing can be changed about them

    @property
    def remaining_today(self) -> list[str]:
        return [leg for leg in self.variants[0].today if leg not in self.departed]

    @property
    def remaining_legs(self) -> list[str]:
        return [*self.remaining_today, *[leg for duty in self.future for leg in duty]]


@dataclass(frozen=True)
class DutyPlan:
    leg_ids: tuple[str, ...]
    deadhead: frozenset[str] = frozenset()
    projected: bool = False


@dataclass
class Option:
    crew_id: str
    rank: str
    pairing_id: str
    variant: str
    move: str
    deadhead_leg: str | None
    cost: int
    breach_prob: float
    fail: np.ndarray | None = None
    code_probs: dict[str, float] = field(default_factory=dict)


@dataclass
class Compiled:
    day: date
    options: list[Option]
    pairings: dict[str, PairingScope]
    crews: dict[str, str]  # crew -> rank
    own_pairing: dict[str, str]  # crew -> its pairing in scope
    affected: list[str]
    rejected: dict[str, Counter]  # pairing -> codes of rejected choices
    original_codes: dict[str, list[str]]  # crew -> codes its own pairing breaks (projected)
    n_paths: int
    checks: int = 0
    # (options that put one deadhead leg on a pairing, an option of the other seat that this leg makes illegal)
    clashes: list[tuple[list[int], int]] = field(default_factory=list)

    def variant(self, pairing_id: str, name: str) -> Variant:
        return next(v for v in self.pairings[pairing_id].variants if v.name == name)


class RuleCompiler:
    def __init__(
        self,
        engine: RiskEngine,
        day: date,
        projected: DelayPaths,
        paths: DelayPaths | None = None,
        now_s: float | None = None,
        max_partners: int = 12,
        partner_window_h: float = 4.0,
    ) -> None:
        self.engine = engine
        self.world: CrewWorld = engine.world
        self.rules = engine.rules
        self.day = day
        self.table = engine.table(day)
        self.projected = projected
        self.paths = paths
        self.now_s = now_s
        self.max_partners = max_partners
        self.partner_window_s = partner_window_h * 3600
        self.scorer = engine.scorer(day)
        self.checks = 0
        self._today: dict[str, tuple[str, int, tuple[str, ...]]] = {}
        for ref in self.world.duties_on(day):
            self._today[ref.crew_id] = (ref.pairing_id, ref.index, ref.leg_ids)

    # Scope ---------------------------------------------------------------------------------------
    def _departed(self, leg_id: str) -> bool:
        return self.now_s is not None and self._dep_s(leg_id) < self.now_s

    def _began_earlier(self, pairing_id: str) -> bool:
        """The pairing's first duty was on an earlier day, so its crew has flown part of it."""
        return self.world.pairings[pairing_id].dates.index(self.day) > 0

    def today_pairing(self, crew_id: str) -> str | None:
        hit = self._today.get(crew_id)
        return hit[0] if hit else None

    def _dep_s(self, leg_id: str) -> float:
        return self.world.leg_objs[leg_id].dep.timestamp()

    def scope(self, crew_ids: list[str]) -> tuple[list[str], list[str]]:
        """Pairings in scope (affected first, then swap partners) and the crews who may fly them."""
        affected_p: list[str] = []
        for c in crew_ids:
            p = self.today_pairing(c)
            if p and p not in affected_p and not all(self._departed(x) for x in self._open_legs(p)):
                affected_p.append(p)
        bases = {self.world.pairings[p].base for p in affected_p}
        starts = [self._dep_s(self._today_legs(p)[0]) for p in affected_p]
        partners: list[tuple[float, str]] = []
        seen: set[str] = set(affected_p)
        for _crew, (pid, _, legs) in sorted(self._today.items()):
            if pid in seen or self.world.pairings[pid].base not in bases:
                continue
            seen.add(pid)
            if self._began_earlier(pid):
                continue
            dep = self._dep_s(legs[0])
            if self.now_s is not None and dep < self.now_s + CALLOUT_S["SWAP"]:
                continue
            gap = min((abs(dep - s) for s in starts), default=np.inf)
            if gap <= self.partner_window_s:
                partners.append((gap, pid))
        partner_ids = [pid for _, pid in sorted(partners)[: self.max_partners]]
        pairings = affected_p + partner_ids
        crews = sorted(
            {c for p in pairings for c in self.world.crew_on(p).values()}
            | {r for b in bases for r in self.world.reserves(b)}
        )
        return pairings, crews

    def _today_legs(self, pairing_id: str) -> tuple[str, ...]:
        p = self.world.pairings[pairing_id]
        return p.duties[p.dates.index(self.day)]

    def _open_legs(self, pairing_id: str) -> list[str]:
        """The pairing's legs from today on."""
        p = self.world.pairings[pairing_id]
        return [leg for duty in p.duties[p.dates.index(self.day) :] for leg in duty]

    def variants(self, pairing_id: str) -> list[Variant]:
        p = self.world.pairings[pairing_id]
        legs = list(self._today_legs(pairing_id))
        out = [Variant("FULL", tuple(legs))]
        t = self.table

        def origin(leg: str) -> str:
            return str(t.origin[t.index[leg]])

        def dest(leg: str) -> str:
            return str(t.dest[t.index[leg]])

        cancelled: list[str] = []
        for k in (1, 2):
            if len(legs) <= 2:
                break
            a, b = legs[-2], legs[-1]
            if self._departed(a):
                break
            round_trip = origin(a) == p.base and dest(b) == p.base and dest(a) == origin(b)
            if not round_trip:
                break
            legs = legs[:-2]
            cancelled = [a, b, *cancelled]
            out.append(Variant(f"CANCEL_{k}", tuple(legs), tuple(cancelled)))
        return out

    # Schedules -----------------------------------------------------------------------------------
    def fixed_before(self, crew_id: str) -> list[Duty]:
        world = self.world
        hist = list(world.history.get(crew_id, []))
        for ref in world.duty_refs(crew_id):
            if ref.service_date < self.day:
                hist.append(world.duty(ref.leg_ids, world.pairings[ref.pairing_id].deadhead))
        return hist

    def fixed_after(self, crew_id: str, scope: set[str]) -> list[DutyPlan]:
        world = self.world
        return [
            DutyPlan(r.leg_ids, world.pairings[r.pairing_id].deadhead)
            for r in world.duty_refs(crew_id)
            if r.service_date >= self.day and r.pairing_id not in scope
        ]

    def projected_duty(self, plan: DutyPlan) -> Duty:
        legs = [self.world.leg(x, x in plan.deadhead) for x in plan.leg_ids]
        idx = [self.table.index[x] for x in plan.leg_ids]
        return delayed_duty(self.rules, legs, list(self.projected.dep[0, idx]), list(self.projected.arr[0, idx]))

    def check_schedule(self, crew_id: str, new: list[DutyPlan], scope: set[str]) -> list[str]:
        """Codes broken anywhere in the crew's schedule (scheduled times and projected today)."""
        seq = sorted([*new, *self.fixed_after(crew_id, scope)], key=lambda d: self._dep_s(d.leg_ids[0]))
        before = self.fixed_before(crew_id)
        hist_plan, hist_proj = list(before), list(before)
        codes: set[str] = set()
        for plan in seq:
            duty = self.world.duty(plan.leg_ids, plan.deadhead)
            codes.update(self.rules.check(hist_plan, duty).codes)
            proj = self.projected_duty(plan) if plan.projected else duty
            codes.update(self.rules.check(hist_proj, proj).codes)
            hist_plan.append(duty)
            hist_proj.append(proj)
            self.checks += 2
        return sorted(codes)

    def schedule_for(self, scope_p: PairingScope, variant: Variant, deadhead: str | None) -> list[DutyPlan]:
        today = ((deadhead,) if deadhead else ()) + variant.today
        dh = frozenset({deadhead}) if deadhead else frozenset()
        pairing_dh = self.world.pairings[scope_p.pairing_id].deadhead
        return [DutyPlan(today, dh | pairing_dh, True), *[DutyPlan(f, pairing_dh) for f in scope_p.future]]

    def _station(self, crew_id: str) -> str:
        hit = self._today.get(crew_id)
        if hit is None:
            return self.world.crews[crew_id].base
        return str(self.table.origin[self.table.index[hit[2][0]]])

    def _started(self, crew_id: str) -> bool:
        hit = self._today.get(crew_id)
        return bool(hit) and self.now_s is not None and self._dep_s(hit[2][0]) - 3600 < self.now_s

    def deadhead_leg(self, crew_id: str, to_station: str, first_dep_s: float, move: str) -> str | None:
        frm = self._station(crew_id)
        t = self.table
        best = None
        for i in range(len(t)):
            if t.origin[i] != frm or t.dest[i] != to_station:
                continue
            if t.sched_arr[i] + MIN_DEADHEAD_CONNECT_S > first_dep_s:
                continue
            if self.now_s is not None and t.sched_dep[i] < self.now_s + CALLOUT_S.get(move, 0):
                continue
            if best is None or t.sched_dep[i] > t.sched_dep[best]:
                best = i
        return None if best is None else str(t.leg_ids[best])

    def risk(
        self, crew_id: str, pairing_id: str, plans: list[DutyPlan], scope: set[str]
    ) -> tuple[float, np.ndarray | None, dict[str, float]]:
        if self.paths is None:
            return 0.0, None, {}
        today = plans[0]
        legs = [self.world.leg(x, x in today.deadhead) for x in today.leg_ids]
        later = sorted([*plans[1:], *self.fixed_after(crew_id, scope)], key=lambda d: self._dep_s(d.leg_ids[0]))
        nxt = self.world.duty(later[0].leg_ids, later[0].deadhead) if later else None
        spec = make_spec(self.rules, self.table, crew_id, pairing_id, legs, self.fixed_before(crew_id), nxt)
        res = self.scorer.evaluate(spec, self.paths.dep, self.paths.arr)
        fail = res.breach | res.missed
        probs = {k: float(v.mean()) for k, v in res.codes.items()}
        probs["MISSED_CONNECTION"] = float(res.missed.mean())
        return float(fail.mean()), fail, probs

    # Compile -------------------------------------------------------------------------------------
    def compile(self, crew_ids: list[str]) -> Compiled:
        pairing_ids, crews = self.scope(crew_ids)
        scope = set(pairing_ids)
        affected_set = {self.today_pairing(c) for c in crew_ids}
        pairings: dict[str, PairingScope] = {}
        for pid in pairing_ids:
            p = self.world.pairings[pid]
            k = p.dates.index(self.day)
            pairings[pid] = PairingScope(
                pid,
                p.base,
                k,
                list(p.duties[k + 1 :]),
                self.variants(pid),
                self.world.crew_on(pid),
                pid in affected_set,
                frozenset(x for x in self._today_legs(pid) if self._departed(x)),
            )
        rank_of = {c: self.world.crews[c].rank for c in crews}
        own = {c: self.today_pairing(c) for c in crews if self.today_pairing(c) in scope}
        options: list[Option] = []
        rejected: dict[str, Counter] = {pid: Counter() for pid in pairing_ids}
        original_codes: dict[str, list[str]] = {}
        for pid, sp in pairings.items():
            for variant in sp.variants:
                first_dep = self._dep_s(variant.today[0])
                start = str(self.table.origin[self.table.index[variant.today[0]]])
                for c in crews:
                    rank = rank_of[c]
                    orig = sp.original.get(rank) == c
                    if not orig and rank not in sp.original:
                        continue
                    move = "KEEP" if orig else ("RESERVE" if self.world.crews[c].is_reserve else "SWAP")
                    if move == "SWAP" and (c not in own or pairings[own[c]].today_index > 0):
                        continue
                    if move != "KEEP" and sp.today_index > 0:
                        continue
                    if (
                        not orig
                        and self.now_s is not None
                        and (first_dep < self.now_s + CALLOUT_S[move] or self._started(c))
                    ):
                        continue
                    deadhead = None
                    if not orig and self._station(c) != start:
                        deadhead = self.deadhead_leg(c, start, first_dep, move)
                        if deadhead is None:
                            rejected[pid][POSITION] += 1
                            continue
                    plans = self.schedule_for(sp, variant, deadhead)
                    codes = self.check_schedule(c, plans, scope)
                    if codes:
                        rejected[pid].update(codes)
                        if orig and variant.name == "FULL":
                            original_codes[c] = codes
                        continue
                    prob, fail, probs = self.risk(c, pid, plans, scope)
                    cost = COSTS[move] + (COSTS["DEADHEAD"] if deadhead else 0) + int(round(RISK_WEIGHT * prob))
                    options.append(Option(c, rank, pid, variant.name, move, deadhead, cost, prob, fail, probs))
        return Compiled(
            self.day,
            options,
            pairings,
            rank_of,
            {c: p for c, p in own.items() if p},
            list(crew_ids),
            rejected,
            original_codes,
            self.paths.n if self.paths is not None else 0,
            self.checks,
            self._clashes(options, pairings, scope),
        )

    def _clashes(
        self, options: list[Option], pairings: dict[str, PairingScope], scope: set[str]
    ) -> list[tuple[list[int], int]]:
        """For every deadhead a choice puts on a pairing: the choices of the other seat that become illegal with it
        (or that bring a deadhead of their own, which this one would then get too)."""
        by_variant: dict[tuple[str, str], list[int]] = {}
        for i, o in enumerate(options):
            by_variant.setdefault((o.pairing_id, o.variant), []).append(i)
        out: list[tuple[list[int], int]] = []
        for (pid, name), idx in by_variant.items():
            sp = pairings[pid]
            variant = next(v for v in sp.variants if v.name == name)
            users: dict[tuple[str, str], list[int]] = {}
            for i in idx:
                if options[i].deadhead_leg is not None:
                    users.setdefault((options[i].rank, str(options[i].deadhead_leg)), []).append(i)
            for (rank, leg), group in users.items():
                plans = self.schedule_for(sp, variant, leg)
                for j in idx:
                    mate = options[j]
                    if mate.rank == rank or mate.deadhead_leg == leg:
                        continue
                    if mate.deadhead_leg is not None or self.check_schedule(mate.crew_id, plans, scope):
                        out.append((group, j))
        return out
