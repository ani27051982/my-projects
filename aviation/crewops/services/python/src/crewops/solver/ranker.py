"""PlanRanker: up to three distinct plans, each checked again against the rules and explained.

After each solve the plan is cut off with a no-good constraint and the model is solved again, so
the plans differ. Every plan is re-verified crew by crew with RuleSet.check before it is returned;
a plan that failed would be dropped and counted (none should, because the compiler only offers
legal choices). A deadhead leg is stored with the pairing, so both of its pilots are verified with it.
Robustness is the share of Monte Carlo delay paths in which no crew in the plan breaks a rule or misses a
connection.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from crewops.solver.compiler import POSITION, Compiled, RuleCompiler
from crewops.solver.model import RecoveryModel, Solution

KEEP_RISK_CODE_MIN = 0.2


@dataclass
class Plan:
    option_id: str
    rank: int
    cost: float
    robustness: float
    crews_changed: int
    changes: list[dict[str, Any]]
    explanation: str
    binding_rules: list[str]
    solution: Solution

    def to_option(self) -> dict[str, Any]:
        return {
            "option_id": self.option_id,
            "rank": self.rank,
            "cost": round(float(self.cost), 2),
            "robustness": round(float(self.robustness), 4),
            "crews_changed": self.crews_changed,
            "changes": self.changes,
            "explanation": self.explanation,
        }


@dataclass
class RankResult:
    status: str
    proven_optimal: bool
    plans: list[Plan]
    solve_seconds: float
    binding_rules: list[str]
    stats: dict[str, Any] = field(default_factory=dict)


def _flight(leg_id: str) -> str:
    return leg_id.split("-")[0]


class PlanRanker:
    def __init__(
        self,
        compiled: Compiled,
        compiler: RuleCompiler,
        option_prefix: str = "scenario",
        max_plans: int = 3,
        allow_cancel: bool = True,
        workers: int = 8,
    ) -> None:
        self.compiled = compiled
        self.compiler = compiler
        self.option_prefix = option_prefix
        self.max_plans = max_plans
        self.model = RecoveryModel(compiled, allow_cancel=allow_cancel, workers=workers)
        self._keep = {
            (o.crew_id, o.pairing_id): o for o in compiled.options if o.move == "KEEP" and o.variant == "FULL"
        }

    # Verification --------------------------------------------------------------------------------
    @staticmethod
    def deadheads(sol: Solution) -> dict[str, str]:
        """The deadhead leg each pairing gets in this plan."""
        return {o.pairing_id: o.deadhead_leg for o in sol.options if o.deadhead_leg}

    def verify(self, sol: Solution) -> list[tuple[str, list[str]]]:
        c = self.compiled
        scope = set(c.pairings)
        chosen = {o.crew_id: o for o in sol.options}
        deadheads = self.deadheads(sol)
        failures = []
        for crew in c.crews:
            o = chosen.get(crew)
            plans = []
            if o is not None:
                plans = self.compiler.schedule_for(
                    c.pairings[o.pairing_id], c.variant(o.pairing_id, o.variant), deadheads.get(o.pairing_id)
                )
            codes = self.compiler.check_schedule(crew, plans, scope)
            if codes:
                failures.append((crew, codes))
        return failures

    # Description ---------------------------------------------------------------------------------
    def changes(self, sol: Solution) -> list[dict[str, Any]]:
        c = self.compiled
        out: list[dict[str, Any]] = []
        seen_swaps: set[frozenset[str]] = set()
        by_seat = {(o.pairing_id, o.rank): o for o in sol.options}
        for pid, sp in c.pairings.items():
            if pid in sol.cancelled:
                out.extend({"type": "CANCEL", "pairing_id": pid, "leg_id": leg} for leg in sp.remaining_legs)
                continue
            variant = c.variant(pid, sol.variants[pid])
            out.extend({"type": "CANCEL", "pairing_id": pid, "leg_id": leg} for leg in variant.cancelled)
            for rank, orig in sorted(sp.original.items()):
                o = by_seat.get((pid, rank))
                if o is None or o.move == "KEEP":
                    continue
                if o.move == "RESERVE":
                    out.append({"type": "RESERVE", "pairing_id": pid, "crew_id": orig, "other_crew_id": o.crew_id})
                else:
                    pair = frozenset({orig, o.crew_id})
                    if pair not in seen_swaps:
                        seen_swaps.add(pair)
                        out.append(
                            {
                                "type": "SWAP",
                                "crew_id": orig,
                                "pairing_id": pid,
                                "other_crew_id": o.crew_id,
                                "other_pairing_id": c.own_pairing[o.crew_id],
                            }
                        )
                if o.deadhead_leg:
                    out.append({"type": "DEADHEAD", "crew_id": o.crew_id, "leg_id": o.deadhead_leg, "pairing_id": pid})
        return out

    def robustness(self, sol: Solution) -> float:
        deadheads = self.deadheads(sol)
        fails = []
        for o in sol.options:
            fail = o.fail
            shared = deadheads.get(o.pairing_id)
            if fail is not None and shared is not None and o.deadhead_leg is None:  # scored without the leg
                sp, variant = self.compiled.pairings[o.pairing_id], self.compiled.variant(o.pairing_id, o.variant)
                plans = self.compiler.schedule_for(sp, variant, shared)
                fail = self.compiler.risk(o.crew_id, o.pairing_id, plans, set(self.compiled.pairings))[1]
            if fail is not None:
                fails.append(fail)
        if not fails:
            return float(1.0 - max((o.breach_prob for o in sol.options), default=0.0))
        return float(1.0 - np.logical_or.reduce(np.stack(fails), axis=0).mean())

    def reason(self, crew: str, pairing: str) -> str:
        codes = self.compiled.original_codes.get(crew)
        if codes:
            return f", whose duty would break {', '.join(codes)} on the forecast delays"
        keep = self._keep.get((crew, pairing))
        if keep is not None and keep.breach_prob > 0:
            return f", who has a {keep.breach_prob:.0%} chance of a breach or missed connection"
        return ""

    def flyable(self, pairing_id: str) -> bool:
        """Some variant of the pairing has a legal crew for every seat (perhaps a dearer one, or one that an earlier
        plan used)."""
        seats = set(self.compiled.pairings[pairing_id].original)
        ranks: dict[str, set[str]] = {}
        for o in self.compiled.options:
            if o.pairing_id == pairing_id:
                ranks.setdefault(o.variant, set()).add(o.rank)
        return any(seats <= found for found in ranks.values())

    def binding(self, changes: list[dict[str, Any]]) -> list[str]:
        codes: set[str] = set()
        moved = {(ch.get("crew_id"), ch.get("pairing_id")) for ch in changes if ch["type"] in ("RESERVE", "SWAP")}
        moved |= {
            (orig, ch["pairing_id"])
            for ch in changes
            if ch["type"] == "CANCEL"
            for orig in self.compiled.pairings[ch["pairing_id"]].original.values()
        }
        for crew, pid in moved:
            codes.update(self.compiled.original_codes.get(crew, []))
            keep = self._keep.get((crew, pid))
            if keep is not None:
                codes.update(k for k, p in keep.code_probs.items() if p >= KEEP_RISK_CODE_MIN)
        return sorted(codes)

    def explain(self, sol: Solution, changes: list[dict[str, Any]], robustness: float) -> str:
        parts: list[str] = []
        cancels: dict[str, list[str]] = {}
        for ch in changes:
            kind = ch["type"]
            if kind == "RESERVE":
                parts.append(
                    f"Reserve {ch['other_crew_id']} takes pairing {ch['pairing_id']} from {ch['crew_id']}"
                    f"{self.reason(ch['crew_id'], ch['pairing_id'])}."
                )
            elif kind == "SWAP":
                parts.append(
                    f"{ch['crew_id']} and {ch['other_crew_id']} swap pairings {ch['pairing_id']} and "
                    f"{ch['other_pairing_id']}{self.reason(ch['crew_id'], ch['pairing_id'])}."
                )
            elif kind == "DEADHEAD":
                parts.append(
                    f"{ch['crew_id']} rides {_flight(ch['leg_id'])} as a passenger to reach the start of "
                    f"{ch['pairing_id']}."
                )
            else:
                cancels.setdefault(ch["pairing_id"], []).append(_flight(ch["leg_id"]))
        for pid, flights in cancels.items():
            sp = self.compiled.pairings[pid]
            crews = ", ".join(sorted(sp.original.values()))
            if pid in sol.cancelled:
                today = [_flight(x) for x in sp.remaining_today]
                later = len(flights) - len(today)
                parts_of_it = [f"today {', '.join(today)}"] if today else []
                parts_of_it += [f"{later} legs on later days"] if later else []
                why = (
                    "legal crews exist for it, but not in this plan"
                    if self.flyable(pid)
                    else ("no legal crew could fly it")
                )
                parts.append(f"Cancel the rest of {pid} ({', plus '.join(parts_of_it)}); {why}.")
            else:
                what = "the last round trip" if len(flights) == 2 else "the last two round trips"
                parts.append(f"Cancel {what} of {pid} ({', '.join(flights)}) so {crews} stay legal.")
        kept = sorted(o.crew_id for o in sol.options if o.move == "KEEP" and o.crew_id in self.compiled.affected)
        if kept:
            parts.append(f"{', '.join(kept)} keep their pairings.")
        if not changes:
            parts.insert(0, "No change: every affected crew stays legal on its pairing at the forecast delays.")
        n = self.compiled.n_paths
        if n:
            parts.append(
                f"Robustness {robustness:.2f}: in {robustness:.0%} of {n:,} delay paths no crew in this plan "
                "breaks a duty rule or misses a connection."
            )
        return " ".join(parts)

    # Ranking -------------------------------------------------------------------------------------
    def no_plan_rules(self) -> list[str]:
        counts: Counter = Counter()
        for pid, sp in self.compiled.pairings.items():
            if sp.affected:
                counts.update({k: v for k, v in self.compiled.rejected[pid].items() if k != POSITION})
        rules = [code for code, _ in counts.most_common(3)]
        return rules or ["NO_ELIGIBLE_CREW"]

    def rank(self, budget_s: float) -> RankResult:
        started = time.perf_counter()
        plans: list[Plan] = []
        first: Solution | None = None
        dropped = 0
        tries = 0
        while len(plans) < self.max_plans and tries < self.max_plans + 3:
            tries += 1
            left = budget_s - (time.perf_counter() - started)
            if left <= 0.05:
                break
            share = left * (0.6 if first is None and self.max_plans > 1 else 1.0 / (self.max_plans - len(plans)))
            sol = self.model.solve(share)
            if first is None:
                first = sol
            if not sol.found:
                break
            self.model.add_no_good(sol)
            if self.verify(sol):
                dropped += 1
                continue
            changes = self.changes(sol)
            robust = self.robustness(sol)
            plans.append(
                Plan(
                    f"{self.option_prefix}-opt{len(plans) + 1}",
                    len(plans) + 1,
                    sol.objective,
                    robust,
                    len({x for ch in changes for x in (ch.get("crew_id"), ch.get("other_crew_id")) if x}),
                    changes,
                    self.explain(sol, changes, robust),
                    self.binding(changes),
                    sol,
                )
            )
        elapsed = time.perf_counter() - started
        if plans and first is not None:
            status = "OPTIMAL" if first.status == "OPTIMAL" else "FEASIBLE"
        elif first is None or first.status == "UNKNOWN":
            status = "TIMEOUT_NO_PLAN"
        else:
            status = "NO_LEGAL_PLAN"
        binding: list[str] = []
        for p in plans:
            binding.extend(code for code in p.binding_rules if code not in binding)
        if status == "NO_LEGAL_PLAN":
            binding = self.no_plan_rules()
        stats = {"model": self.model.size(), "plans_dropped_by_verification": dropped, "no_good_cuts": self.model.cuts}
        return RankResult(status, status == "OPTIMAL", plans, elapsed, binding, stats)
