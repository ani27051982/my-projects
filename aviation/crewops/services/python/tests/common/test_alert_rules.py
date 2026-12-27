# Author: Animesh Kumar Dubey
"""Every CrewOps metric, label and label value that an alert or a dashboard panel reads must be written by the code.
A rule about something nobody counts stays quiet for ever, which looks the same as "all is well"."""

from __future__ import annotations

import ast
import itertools
import json
import re
from pathlib import Path

import pytest
import yaml

from crewops.common.paths import project_root
from crewops.common.telemetry import Metrics

ROOT = project_root()
SRC = ROOT / "services" / "python" / "src" / "crewops"
JAVA = ROOT / "services" / "java"
RULES = ROOT / "deploy" / "compose" / "prometheus" / "alerts.yml"
DASHBOARD = ROOT / "deploy" / "compose" / "grafana" / "dashboards" / "crewops.json"
WRITERS = {"count": ("topic", "outcome"), "observe": ("step",), "set": ("name",)}


def _written() -> dict[str, set[tuple[str | None, ...]]]:
    """What the code passes to Metrics.count, observe and set; None stands for a value known only at run time."""
    out: dict[str, set[tuple[str | None, ...]]] = {name: set() for name in WRITERS}

    def values(node: ast.expr, names: dict[str, str]) -> list[str | None]:
        if isinstance(node, ast.Constant):
            return [str(node.value)]
        if isinstance(node, ast.IfExp):
            return values(node.body, names) + values(node.orelse, names)
        return [names.get(node.id) if isinstance(node, ast.Name) else None]

    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text())
        names = {
            t.id: n.value.value
            for n in tree.body
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
            for t in n.targets
            if isinstance(t, ast.Name)
        }
        for call in ast.walk(tree):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in WRITERS:
                if "metrics" not in ast.unparse(call.func.value):
                    continue
                width = len(WRITERS[call.func.attr])
                args = [values(a, names) for a in call.args[:width]]
                args += [["ok"]] * (width - len(args))  # the default outcome
                out[call.func.attr].update(itertools.product(*args))
    return out


def _expressions() -> list[tuple[str, str]]:
    rules = [(r["alert"], r["expr"]) for g in yaml.safe_load(RULES.read_text())["groups"] for r in g["rules"]]
    panels = json.loads(DASHBOARD.read_text())["panels"]
    return rules + [(p["title"], t["expr"]) for p in panels for t in p.get("targets", [])]


def _labels() -> dict[str, set[str]]:
    metrics = Metrics("check")
    metrics.count("t")
    metrics.observe("s", 1)
    metrics.set("n", 1)
    metrics.breaker_state("b", 0)
    metrics.rejected("g", "n")
    metrics.retried("n")
    return {s.name: set(s.labels) for family in metrics.registry.collect() for s in family.samples}


def _written_by_java(metric: str) -> bool:
    dotted = metric.removesuffix("_total").replace("_", ".")
    return any(dotted in p.read_text() for p in JAVA.glob("*/src/main/**/*.java"))


def problems(expr: str) -> list[str]:
    """What this expression reads that no service writes."""
    out, labels, written = [], _labels(), _written()
    for part in re.split(r"\bor\b", expr):
        found = re.findall(r"\b(crewops_\w+)(?:\{([^}]*)\})?", part)
        known: set[str] = {"job", "instance"} | set(re.findall(r'label_replace\([^"]*"(\w+)"', part))
        for metric, selector in found:
            if metric not in labels:
                if not _written_by_java(metric):
                    out.append(f"{metric} is not a metric")
                return out
            known |= labels[metric]
            want = dict(re.findall(r'(\w+)=~?"([^"]*)"', selector))
            method = {"topic": "count", "outcome": "count", "step": "observe", "name": "set"}
            for name in {method[k] for k in want if k in method and metric != "crewops_circuit_breaker_state"}:
                patterns = [want.get(label) for label in WRITERS[name]]

                def fits(pair: tuple[str | None, ...], patterns: list[str | None] = patterns) -> bool:
                    run_time_ok = None not in patterns
                    return all(
                        p is None or (run_time_ok if v is None else re.fullmatch(p, v))
                        for p, v in zip(patterns, pair, strict=True)
                    ) and any(v is not None for v in pair)

                if not any(fits(pair) for pair in written[name]):
                    out.append(f"{metric}{{{selector}}} is never written")
        if found:
            for group in re.findall(r"\bby\s*\(([^)]*)\)", part):
                out += [f"no label {g}" for g in re.split(r"\s*,\s*", group.strip()) if g not in known]
    return out


@pytest.mark.parametrize(("name", "expr"), _expressions(), ids=lambda v: v if len(v) < 60 and "(" not in v else "")
def test_what_is_read_is_also_written(name, expr):
    assert problems(expr) == []


@pytest.mark.parametrize(
    "expr",
    [
        'crewops_value{name="forecast_coverage"} < 0.7',
        'increase(crewops_events_total{outcome="lost"}[5m])',
        'sum by (outcome) (rate(crewops_events_total{topic="recovery.options.v1"}[5m]))',
        "max by (service, name) (crewops_circuit_breaker_state)",
        "crewops_nothing_total",
    ],
)
def test_the_check_itself_finds_a_dead_expression(expr):
    assert problems(expr)


def test_a_step_can_be_slower_than_the_alert_limit():
    metrics = Metrics("check")
    metrics.observe("solve", 75.0)
    limits = [
        float(s.labels["le"]) for f in metrics.registry.collect() for s in f.samples if s.name.endswith("_bucket")
    ]
    assert sorted(limits)[-2] > 60, "the largest limit below infinity must lie above the 60 s of SolverSlow"


def test_the_helm_chart_ships_the_same_rules():
    helm = ROOT / "deploy" / "helm" / "crewops" / "files"
    assert (helm / "prometheus-alerts.yml").read_text() == RULES.read_text()
    log_rules: Path = ROOT / "deploy" / "compose" / "loki" / "rules" / "fake" / "crewops-logs.yaml"
    assert (helm / "loki-rules.yaml").read_text() == log_rules.read_text()
