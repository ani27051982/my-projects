"""Plain template briefing, filled only from the fact sheet. Used by the stand-in backend and as the
fallback whenever a model's draft fails the grounding check."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from crewops.briefing.facts import ChangeFact, FactSheet, fmt_num, fmt_pct, fmt_time

AUDIENCES = ("crew", "dispatcher")
RISK_WORDS = {"DUTY_BREACH": "duty-limit breach", "MISSED_CONNECTION": "missed connection"}
EFFECT_WORDS = {"CLOSED": "closed", "REDUCED": "reduced capacity", "NONE": "no capacity effect"}
TOP_RISKS = 5


def _change(change: ChangeFact) -> str:
    kind = change.type
    if kind == "SWAP":
        return f"swap crew {change.crew_id} with crew {change.other_crew_id} on pairing {change.pairing_id}"
    if kind == "RESERVE":
        return f"reserve crew {change.other_crew_id} takes pairing {change.pairing_id} from crew {change.crew_id}"
    if kind == "DEADHEAD":
        leg = f" on leg {change.leg_id}" if change.leg_id else ""
        return f"deadhead crew {change.crew_id}{leg}"
    leg = change.leg_id or change.pairing_id
    return f"cancel {leg}"


def render(facts: FactSheet, audience: str = "dispatcher") -> str:
    if audience not in AUDIENCES:
        raise ValueError(f"audience must be one of {AUDIENCES}")
    lines = [f"Shift {facts.shift_id} briefing for {audience}, facts as of {fmt_time(facts.generated_at)}."]
    if facts.risks:
        threshold = f" above the {fmt_pct(facts.risk_threshold)} threshold" if facts.risk_threshold is not None else ""
        lines.append(f"Crews at risk{threshold}: {len(facts.risks)}.")
        for r in facts.risks[:TOP_RISKS]:
            flights = f" (flights {', '.join(r.flights)})" if r.flights else ""
            lines.append(
                f"- Crew {r.crew_id}: {RISK_WORDS.get(r.type, r.type)} risk {fmt_pct(r.probability)} "
                f"on pairing {r.pairing_id}{flights}."
            )
    elif facts.risk_threshold is None:
        lines.append("No risk run seen yet, so this briefing says nothing about crews at risk.")
    else:
        lines.append(f"No crew is above the {fmt_pct(facts.risk_threshold)} risk threshold.")
    for plan in facts.plans:
        if not plan.options:
            lines.append(f"Recovery plan status for scenario {plan.scenario_id}: {plan.status}.")
            continue
        lines.append(
            f"Recovery options for scenario {plan.scenario_id}: {len(plan.options)}. Plan status {plan.status}."
        )
        shown = plan.options if audience == "dispatcher" else plan.options[:1]
        for o in shown:
            actions = "; ".join(_change(c) for c in o.changes) or "no roster change"
            cost = f", cost {fmt_num(o.cost)}" if audience == "dispatcher" else ""
            lines.append(f"- Option {o.rank} ({o.option_id}){cost}, robustness {fmt_pct(o.robustness)}: {actions}.")
    for n in facts.notams:
        where = f"{n.station} runway {n.runway}" if n.runway else n.station
        lines.append(
            f"- NOTAM {n.notam_id}: {where} {EFFECT_WORDS.get(n.capacity_effect, n.capacity_effect)} "
            f"from {fmt_time(n.start)} to {fmt_time(n.end)}."
        )
    for w in facts.weather:
        parts = []
        if w.wind_kt is not None:
            parts.append(f"wind {fmt_num(w.wind_kt)} kt" + (f" gusting {fmt_num(w.gust_kt)} kt" if w.gust_kt else ""))
        if w.visibility_mi is not None:
            parts.append(f"visibility {fmt_num(w.visibility_mi)} mi")
        lines.append(f"- Weather {w.station} at {fmt_time(w.observed_at)}: {', '.join(parts) or 'no readings'}.")
    return "\n".join(lines)
