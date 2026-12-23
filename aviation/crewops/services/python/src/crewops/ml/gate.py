"""Promotion gate: the candidate must beat both baselines' pinball loss on the test months (overall and, by
default, on every horizon) and keep p10-p90 coverage within 80% plus or minus 5 points after calibration."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class GateResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def promotion_gate(
    results: dict,
    candidate: str = "gnn",
    baselines: tuple[str, ...] = ("propagation", "hgb"),
    target: float = 0.8,
    tolerance: float = 0.05,
    per_horizon: bool = True,
) -> GateResult:
    models = results["models"]
    if candidate not in models:
        return GateResult(False, [f"no results for candidate {candidate}"])
    cand = models[candidate]["calibrated"]
    scopes = [("overall", cand["overall"])]
    if per_horizon:
        scopes += [(f"h{h}", m) for h, m in sorted(cand["by_horizon"].items(), key=lambda kv: int(kv[0]))]
    checks, reasons = [], []
    for scope, cm in scopes:
        for base in baselines:
            if base not in models:
                reasons.append(f"no results for baseline {base}")
                continue
            bres = models[base]["calibrated"]
            bm = bres["overall"] if scope == "overall" else bres["by_horizon"][scope[1:]]
            ok = cm["pinball"] < bm["pinball"]
            checks.append(
                {
                    "check": f"pinball<{base}",
                    "scope": scope,
                    "candidate": cm["pinball"],
                    "reference": bm["pinball"],
                    "passed": ok,
                }
            )
            if not ok:
                reasons.append(f"{scope}: pinball {cm['pinball']:.3f} not below {base} {bm['pinball']:.3f}")
        cov = cm["coverage_80"]
        ok = abs(cov - target) <= tolerance + 1e-12
        checks.append({"check": "coverage_80", "scope": scope, "candidate": cov, "reference": target, "passed": ok})
        if not ok:
            reasons.append(f"{scope}: coverage {cov:.3f} outside {target - tolerance:.2f}-{target + tolerance:.2f}")
    return GateResult(not reasons, reasons, checks)
