"""Field-level evaluation of a NOTAM backend over the labelled set, with the review rate."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from crewops.data.notam_gen import Example
from crewops.notam import standin
from crewops.notam.llm import ChatBackend, LlmError, StandInLlm
from crewops.notam.service import NotamParser
from crewops.notam.validator import NotamValidator

FIELDS = (
    "airport",
    "type",
    "runway",
    "taxiway",
    "start",
    "end",
    "end_estimated",
    "capacity_effect",
    "capacity_reduction_pct",
)
F1_GATE = 0.90
STAND_IN_NOTE = (
    "Deterministic regular-expression rules run over synthetic NOTAMs made by crewops.data.notam_gen, whose "
    "phrasing the rules were written to cover, so a perfect score is expected and is not evidence of quality. "
    "The LLM path has been tested only against this stand-in; these numbers say nothing about a language model "
    "or about real NOTAM text."
)


def _norm(field: str, value: Any) -> Any:
    if value is None:
        return None
    if field == "runway":
        return standin.norm_runway(str(value))
    if field in ("start", "end"):
        text = str(value).replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text).astimezone(UTC)
        except ValueError:
            return text
    return value


def evaluate(
    examples: list[Example], backend: ChatBackend, prompt_version: str = "notam-v1", confidence_min: float = 0.8
) -> dict[str, Any]:
    parser = NotamParser(backend, prompt_version)
    validator = NotamValidator(confidence_min)
    correct = dict.fromkeys(FIELDS, 0)
    tp = pred_nonnull = gold_nonnull = 0
    windows = all_right = reviewed = failed = accepted = accepted_right = 0
    reasons: dict[str, int] = {}
    for ex in examples:
        try:
            raw = parser.parse(ex.text)
        except LlmError:
            raw = {}
            failed += 1
        result = validator.validate(raw, ex.text)
        doc = result.parsed.to_doc() if result.parsed else raw
        hits = {}
        for f in FIELDS:
            gold, pred = _norm(f, ex.gold.get(f)), _norm(f, doc.get(f))
            hits[f] = gold == pred
            correct[f] += hits[f]
            gold_nonnull += gold is not None
            pred_nonnull += pred is not None
            tp += hits[f] and gold is not None
        windows += hits["start"] and hits["end"]
        every = all(hits.values())
        all_right += every
        if result.ok:
            accepted += 1
            accepted_right += every
        else:
            reviewed += 1
            for issue in result.issues:
                kind = issue.split(" ", 1)[0].rstrip(":")
                reasons[kind] = reasons.get(kind, 0) + 1
    n = len(examples)
    precision = tp / pred_nonnull if pred_nonnull else 0.0
    recall = tp / gold_nonnull if gold_nonnull else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    is_stand_in = isinstance(backend, StandInLlm)
    return {
        "parser": "stand-in parser, not a language model" if is_stand_in else f"language model {backend.model_id}",
        "note": STAND_IN_NOTE if is_stand_in else "",
        "model_id": backend.model_id,
        "prompt_version": prompt_version,
        "confidence_min": confidence_min,
        "examples": n,
        "field_accuracy": {f: round(correct[f] / n, 4) if n else 0.0 for f in FIELDS},
        "field_f1": {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)},
        "f1_gate": F1_GATE,
        "passes_gate": f1 >= F1_GATE,
        "exact_window_rate": round(windows / n, 4) if n else 0.0,
        "all_fields_correct_rate": round(all_right / n, 4) if n else 0.0,
        "review_rate": round(reviewed / n, 4) if n else 0.0,
        "auto_accepted": accepted,
        "auto_accepted_all_correct_rate": round(accepted_right / accepted, 4) if accepted else 0.0,
        "auto_accepted_with_an_error": accepted - accepted_right,
        "backend_failures": failed,
        "review_reasons": dict(sorted(reasons.items())),
    }


def write(result: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return path
