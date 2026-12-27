"""RecoveryModel: the CP-SAT model over the compiled legal choices.

Variables: one boolean per legal crew-to-pairing choice (x), one per pairing variant (y: as planned
or with round trips cancelled) and one per pairing cancelled outright (z). Constraints: each pairing
takes exactly one variant or is cancelled (only while it has a leg that has not left); each seat
(captain, first officer) of the chosen variant is covered by exactly one crew; each crew flies at most
one pairing; a crew moved onto another crew's pairing is a swap, so that crew must take the first
crew's pairing in return; a deadhead goes with no choice of the other seat that it makes illegal. The
objective adds move costs, cancellation costs and the risk penalty carried by each choice.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from crewops.data.crews import RANKS
from crewops.solver.compiler import COSTS, Compiled, Option

STATUS = {
    cp_model.OPTIMAL: "OPTIMAL",
    cp_model.FEASIBLE: "FEASIBLE",
    cp_model.INFEASIBLE: "INFEASIBLE",
    cp_model.MODEL_INVALID: "MODEL_INVALID",
    cp_model.UNKNOWN: "UNKNOWN",
}


@dataclass
class Solution:
    status: str
    objective: float
    bound: float
    options: list[Option] = field(default_factory=list)
    variants: dict[str, str] = field(default_factory=dict)
    cancelled: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def found(self) -> bool:
        return self.status in ("OPTIMAL", "FEASIBLE")


class RecoveryModel:
    def __init__(self, compiled: Compiled, allow_cancel: bool = True, workers: int = 8) -> None:
        self.compiled = compiled
        self.allow_cancel = allow_cancel
        self.workers = workers
        self.model = cp_model.CpModel()
        self.x: list[cp_model.IntVar] = []
        self.y: dict[tuple[str, str], cp_model.IntVar] = {}
        self.z: dict[str, cp_model.IntVar] = {}
        self.moves: dict[tuple[str, str, str], cp_model.IntVar] = {}
        self.cuts = 0
        self._build()

    def _build(self) -> None:
        c, m = self.compiled, self.model
        self.x = [m.new_bool_var(f"x_{o.crew_id}_{o.pairing_id}_{o.variant}_{i}") for i, o in enumerate(c.options)]
        by_seat: dict[tuple[str, str, str], list[int]] = defaultdict(list)
        by_crew: dict[str, list[int]] = defaultdict(list)
        by_crew_pairing: dict[tuple[str, str], list[int]] = defaultdict(list)
        for i, o in enumerate(c.options):
            by_seat[(o.pairing_id, o.variant, o.rank)].append(i)
            by_crew[o.crew_id].append(i)
            by_crew_pairing[(o.crew_id, o.pairing_id)].append(i)
        by_move: dict[tuple[str, str, str], list[int]] = defaultdict(list)
        for i, o in enumerate(c.options):
            by_move[(o.pairing_id, o.rank, o.move)].append(i)
        for key, idx in sorted(by_move.items()):
            move = m.new_bool_var(f"m_{'_'.join(key)}")
            m.add(move == sum(self.x[i] for i in idx))
            self.moves[key] = move
        objective = [o.cost * self.x[i] for i, o in enumerate(c.options)]
        for pid, sp in c.pairings.items():
            choices = []
            for v in sp.variants:
                y = m.new_bool_var(f"y_{pid}_{v.name}")
                self.y[(pid, v.name)] = y
                choices.append(y)
                objective.append(COSTS["CANCEL_LEG"] * len(v.cancelled) * y)
                for rank in RANKS:
                    if rank in sp.original:
                        m.add(sum(self.x[i] for i in by_seat[(pid, v.name, rank)]) == y)
            if self.allow_cancel and sp.remaining_legs:
                z = m.new_bool_var(f"z_{pid}")
                self.z[pid] = z
                choices.append(z)
                objective.append(COSTS["CANCEL_LEG"] * len(sp.remaining_legs) * z)
            m.add_exactly_one(choices)
        for idx in by_crew.values():
            m.add_at_most_one(self.x[i] for i in idx)
        for i, o in enumerate(c.options):
            if o.move != "SWAP":
                continue
            own = c.own_pairing[o.crew_id]
            partner = c.pairings[o.pairing_id].original.get(o.rank)
            back = by_crew_pairing.get((partner, own), []) if partner else []
            if back:
                m.add(sum(self.x[j] for j in back) >= self.x[i])
            else:
                m.add(self.x[i] == 0)
        for users, other in c.clashes:
            m.add(sum(self.x[i] for i in users) + self.x[other] <= 1)
        m.minimize(sum(objective))

    def solve(self, time_limit_s: float, seed: int = 0) -> Solution:
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = max(time_limit_s, 0.01)
        solver.parameters.num_workers = self.workers
        solver.parameters.random_seed = seed
        code = solver.solve(self.model)
        status = STATUS.get(code, "UNKNOWN")
        sol = Solution(status, 0.0, 0.0, seconds=solver.wall_time)
        if status not in ("OPTIMAL", "FEASIBLE"):
            return sol
        sol.objective = solver.objective_value
        sol.bound = solver.best_objective_bound
        sol.options = [o for i, o in enumerate(self.compiled.options) if solver.value(self.x[i])]
        sol.variants = {pid: name for (pid, name), y in self.y.items() if solver.value(y)}
        sol.cancelled = sorted(pid for pid, z in self.z.items() if solver.value(z))
        return sol

    def add_no_good(self, sol: Solution) -> None:
        """Forbid this plan's structure (which seats change and how, which legs are cancelled), so the next
        solve returns a plan that really differs, not the same plan with another interchangeable reserve."""
        keys = {(o.pairing_id, o.rank, o.move) for o in sol.options}
        lits = [self.moves[k] for k in sorted(keys)]
        lits += [self.y[(pid, name)] for pid, name in sorted(sol.variants.items())]
        lits += [self.z[pid] for pid in sol.cancelled]
        self.model.add(sum(lits) <= len(lits) - 1)
        self.cuts += 1

    def size(self) -> dict[str, int]:
        proto = self.model.proto
        return {
            "variables": len(proto.variables),
            "constraints": len(proto.constraints),
            "choices": len(self.compiled.options),
            "variants": len(self.y),
            "cancel_vars": len(self.z),
        }
