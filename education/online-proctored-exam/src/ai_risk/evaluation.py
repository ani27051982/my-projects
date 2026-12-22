"""Measure risk models and decide whether one may be released. Author: Animesh Kumar Dubey.

A session is scored again after every window, and one score over the threshold is enough to ask
for a review. So the false-positive rate here is the share of honest sessions flagged at ANY
moment, not only at the end, which would look several times better than what students would meet.
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from ai_risk.features import MIN_OBSERVED_SECONDS
from ai_risk.synthetic import SyntheticSessions

Arrays = Mapping[str, np.ndarray]
ScoreFn = Callable[[Arrays, Arrays], np.ndarray]

TARGET_FPR = 0.02
FPR_TOLERANCE = 0.005
MAX_GROUP_FPR_GAP = 0.02
MAX_ECE = 0.02
MAX_TABLE_ERROR = 0.005
MIN_GROUP_SIZE = 200
"""Groups with fewer honest sessions are shown but are too small to judge."""


@dataclass(frozen=True)
class Dataset:
    totals: Arrays
    active: Arrays
    label: np.ndarray
    groups: dict[str, np.ndarray]
    running: Arrays | None = None  # totals after each window, when they are known
    behaviour: np.ndarray | None = None

    @classmethod
    def from_synthetic(cls, sessions: SyntheticSessions) -> "Dataset":
        running = sessions.running_totals()
        return cls(
            totals={name: values[:, -1] for name, values in running.items()},
            active=sessions.active,
            label=sessions.violation,
            groups=sessions.groups,
            running=running,
            behaviour=sessions.behaviour,
        )

    def highest_score(self, score: ScoreFn) -> np.ndarray:
        """The highest score at any moment at which a review could have been asked for."""
        if self.running is None:
            totals, active = self.totals, self.active
        else:
            totals = self.running
            active = {name: values[:, None] for name, values in self.active.items()}
        scores = np.where(
            totals["observed_seconds"] >= MIN_OBSERVED_SECONDS, score(totals, active), 0.0
        )
        return scores if self.running is None else scores.max(axis=1)


@dataclass(frozen=True)
class Scored:
    """One model's scores on one dataset."""

    label: np.ndarray
    final: np.ndarray
    flagged: np.ndarray


def choose_threshold(highest: np.ndarray, label: np.ndarray, target: float = TARGET_FPR) -> float:
    """The lowest threshold, to 4 decimals, that flags at most `target` of honest sessions."""
    honest = np.sort(highest[~label])[::-1]
    allowed = int(np.floor(target * len(honest)))
    # Scores are rounded to 4 decimals when served, so one step above the first score not allowed.
    return round(float(honest[allowed].round(4)) + 1e-4, 4)


def expected_calibration_error(label: np.ndarray, score: np.ndarray, bins: int = 10) -> float:
    """Mean gap between score and observed rate over ten equally filled bins."""
    parts = np.array_split(np.argsort(score, kind="stable"), bins)
    gaps = [len(p) * abs(label[p].mean() - score[p].mean()) for p in parts if len(p)]
    return float(sum(gaps) / len(label))


def point_metrics(scored: Scored, rows: np.ndarray | slice = slice(None)) -> dict[str, float]:
    label, final, flagged = scored.label[rows], scored.final[rows], scored.flagged[rows]
    probability = np.clip(final, 0, 1)  # the points of the rules can go over 1
    return {
        "auprc": float(average_precision_score(label, final)),
        "roc_auc": float(roc_auc_score(label, final)),
        "recall": float(flagged[label].mean()),
        "fpr": float(flagged[~label].mean()),
        "brier": float(np.mean((probability - label) ** 2)),
        "ece": expected_calibration_error(label, probability),
    }


def metrics_with_intervals(scored: Scored, seed: int, rounds: int) -> dict[str, dict[str, float]]:
    """Every metric with a 95% bootstrap interval over sessions."""
    rng = np.random.default_rng(seed)
    n = len(scored.label)
    samples = [point_metrics(scored, rng.integers(0, n, n)) for _ in range(rounds)]
    result = {}
    for name, value in point_metrics(scored).items():
        low, high = np.quantile([sample[name] for sample in samples], [0.025, 0.975])
        result[name] = {
            "value": round(value, 4),
            "low": round(float(low), 4),
            "high": round(float(high), 4),
        }
    return result


def rate_with_interval(hits: np.ndarray) -> dict[str, float]:
    """A share with its 95% Wilson interval, which stays sensible for small groups."""
    n, rate, z = len(hits), float(hits.mean()), 1.96
    middle = (rate + z * z / (2 * n)) / (1 + z * z / n)
    half = z / (1 + z * z / n) * math.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n))
    return {
        "n": n,
        "value": round(rate, 4),
        "low": round(max(middle - half, 0.0), 4),
        "high": round(min(middle + half, 1.0), 4),
    }


def group_table(scored: Scored, groups: Mapping[str, np.ndarray]) -> dict[str, dict[str, Any]]:
    """False-positive rate and recall for every group of every attribute."""
    table: dict[str, dict[str, Any]] = {}
    for attribute, membership in groups.items():
        table[attribute] = {}
        for group in np.unique(membership):
            inside = membership == group
            honest = scored.flagged[inside & ~scored.label]
            guilty = scored.flagged[inside & scored.label]
            table[attribute][str(group)] = {
                "fpr": rate_with_interval(honest) if len(honest) else None,
                "recall": rate_with_interval(guilty) if len(guilty) else None,
            }
    return table


def fpr_gaps(table: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    """Highest minus lowest false-positive rate within each attribute."""
    gaps = {}
    for attribute, groups in table.items():
        rates = [g["fpr"]["value"] for g in groups.values() if g["fpr"]]
        judged = [
            g["fpr"]["value"]
            for g in groups.values()
            if g["fpr"] and g["fpr"]["n"] >= MIN_GROUP_SIZE
        ]
        if len(judged) > 1:
            gaps[attribute] = round(max(judged) - min(judged), 4)
        elif len(rates) > 1:
            gaps[attribute] = float("nan")  # shown as not judged, never as passed
    return gaps


def release_gate(report: Mapping[str, Any]) -> list[str]:
    """Return why the model may not be released. An empty list means it may."""
    model, rules = report["models"]["additive"], report["models"]["rules"]
    failures = []
    if model["auprc"]["value"] <= rules["auprc"]["value"]:
        failures.append("does not rank sessions better than the rules (AUPRC)")
    if model["fpr"]["value"] > TARGET_FPR + FPR_TOLERANCE:
        failures.append(f"flags {model['fpr']['value']:.2%} of honest sessions")
    if model["ece"]["value"] > MAX_ECE:
        failures.append(f"scores are not calibrated (ECE {model['ece']['value']:.3f})")
    if report["table_error"] > MAX_TABLE_ERROR:
        failures.append(f"exported tables differ from the network by {report['table_error']:.4f}")
    for attribute, gap in report["fpr_gaps"].items():
        if not gap <= MAX_GROUP_FPR_GAP:
            failures.append(f"false-positive rates differ too much by {attribute} ({gap:.2%})")
    return failures
