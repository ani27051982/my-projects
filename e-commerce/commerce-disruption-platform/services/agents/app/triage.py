# Author: Animesh Kumar Dubey
"""Event triage: urgency and disruption category of an operational event summary.

Two providers, selected with ``TRIAGE_PROVIDER``:

* ``keyword`` (default): deterministic weighted keyword rules. No download, microseconds per
  event, suitable for CI, local runs and the Kafka intake hot path.
* ``huggingface``: a ``transformers`` zero-shot-classification pipeline. The default model,
  ``typeform/distilbert-base-uncased-mnli`` (DistilBERT fine-tuned on MultiNLI, about 67M
  parameters and a 268 MB download), runs on CPU. ``TRIAGE_MODEL`` picks another NLI model, such
  as ``MoritzLaurer/deberta-v3-base-zeroshot-v2.0`` for better accuracy at about 0.7 GB.

The category is classified independently of the declared disruption type, so a mismatch can be
flagged. ``other`` means no category was recognised; it is not counted as a mismatch.
Classification never raises on odd text: a failing model falls back to the keyword rules and
the result names the provider that actually produced it.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import unicodedata
from collections.abc import Callable
from typing import Any

URGENCY_LABELS = ("urgent", "routine", "informational")
CATEGORY_LABELS = (
    "supplier_delay",
    "carrier_outage",
    "warehouse_backlog",
    "inventory_shortage",
    "other",
)
TRIAGE_PROVIDERS = ("keyword", "huggingface")
KEYWORD_MODEL_NAME = "keyword-rules-v1"
DEFAULT_ZERO_SHOT_MODEL = "typeform/distilbert-base-uncased-mnli"
MAX_TRIAGE_CHARS = 4_000
MAX_MODEL_CHARS = 1_500

logger = logging.getLogger("commerce.agents.triage")

_URGENCY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "urgent": (
        "urgent",
        "urgently",
        "immediately",
        "immediate",
        "asap",
        "critical",
        "emergency",
        "outage",
        "halted",
        "shut down",
        "shutdown",
        "fire",
        "flood",
        "flooded",
        "flooding",
        "hurricane",
        "earthquake",
        "strike",
        "stockout",
        "stock-out",
        "out of stock",
        "zero stock",
        "severe",
        "sev1",
        "sev-1",
        "recall",
        "cancelled",
        "canceled",
        "closed",
        "down",
        "failed",
        "failure",
        "blocked",
    ),
    "routine": (
        "delay",
        "delayed",
        "late",
        "backlog",
        "behind",
        "slower",
        "rescheduled",
        "pushed",
        "partial",
        "low stock",
        "pending",
        "congestion",
    ),
    "informational": (
        "fyi",
        "for information",
        "informational",
        "no action",
        "resolved",
        "restored",
        "recovered",
        "back to normal",
        "on track",
        "planned maintenance",
        "scheduled maintenance",
        "reminder",
        "weekly report",
        "summary report",
        "notice",
    ),
}
_URGENCY_WEIGHTS = {"urgent": 1.5, "routine": 1.0, "informational": 1.4}

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "supplier_delay": (
        "supplier",
        "suppliers",
        "vendor",
        "vendors",
        "inbound",
        "purchase order",
        "manufacturer",
        "factory",
        "production",
        "port",
        "customs",
        "container",
        "vessel",
    ),
    "carrier_outage": (
        "carrier",
        "carriers",
        "courier",
        "ups",
        "fedex",
        "dhl",
        "usps",
        "linehaul",
        "last mile",
        "last-mile",
        "tracking",
        "pickup",
        "pickups",
        "parcel",
        "parcels",
        "truck",
        "trucks",
        "trucking",
        "outage",
        "delivery network",
    ),
    "warehouse_backlog": (
        "warehouse",
        "fulfillment center",
        "fulfilment centre",
        "distribution center",
        "distribution centre",
        "picking",
        "pick",
        "packing",
        "backlog",
        "wave",
        "dock",
        "labor",
        "labour",
        "shift",
        "conveyor",
        "wms",
    ),
    "inventory_shortage": (
        "stockout",
        "stock-out",
        "out of stock",
        "inventory",
        "on hand",
        "on-hand",
        "shortage",
        "short",
        "sku",
        "skus",
        "stock level",
        "safety stock",
        "oversold",
        "allocation",
    ),
}

_URGENCY_HYPOTHESES = {
    "urgent": "an urgent disruption that needs immediate action",
    "routine": "a routine operational delay",
    "informational": "an informational update that needs no action",
}
_CATEGORY_HYPOTHESES = {
    "supplier_delay": "a supplier or inbound shipment delay",
    "carrier_outage": "a carrier or delivery service outage",
    "warehouse_backlog": "a warehouse or fulfillment backlog",
    "inventory_shortage": "an inventory or stock shortage",
    "other": "something unrelated to supply chain operations",
}


def _compile(keywords: dict[str, tuple[str, ...]]) -> dict[str, re.Pattern[str]]:
    return {
        label: re.compile(
            r"(?<![a-z0-9])(?:"
            + "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
            + r")(?![a-z0-9])"
        )
        for label, words in keywords.items()
    }


_URGENCY_PATTERNS = _compile(_URGENCY_KEYWORDS)
_CATEGORY_PATTERNS = _compile(_CATEGORY_KEYWORDS)


def normalize_text(text: str, limit: int = MAX_TRIAGE_CHARS) -> str:
    """NFKC, lower case, control characters replaced by spaces, whitespace collapsed."""
    normalized = unicodedata.normalize("NFKC", str(text)[: limit * 2])
    cleaned = "".join(
        " " if unicodedata.category(char).startswith("C") else char for char in normalized
    )
    return " ".join(cleaned.lower().split())[:limit]


def _scores(text: str, patterns: dict[str, re.Pattern[str]], weights: dict[str, float]):
    return {
        label: len(pattern.findall(text)) * weights.get(label, 1.0)
        for label, pattern in patterns.items()
    }


def _pick(raw: dict[str, float], order: tuple[str, ...], default: str) -> tuple[str, float]:
    """Highest score wins, ties broken by label order; smoothed share as the score."""
    total = sum(raw.values())
    if total <= 0:
        return default, round(1.0 / len(order), 4)
    best = max(order, key=lambda label: (raw.get(label, 0.0), -order.index(label)))
    share = (raw[best] + 0.5) / (total + 0.5 * len(order))
    return best, round(share, 4)


def _result(
    urgency: str,
    urgency_score: float,
    category: str,
    category_score: float,
    declared: str,
    provider: str,
    model: str,
) -> dict[str, object]:
    return {
        "urgency": urgency,
        "urgency_score": round(float(urgency_score), 4),
        "category": category,
        "category_score": round(float(category_score), 4),
        "category_matches_declared": category in (declared, "other"),
        "provider": provider,
        "model": model,
    }


class KeywordTriage:
    """Deterministic rules; fast enough to run on every intake event."""

    provider = "keyword"
    model_name = KEYWORD_MODEL_NAME

    def classify(self, summary: str, declared_type: str) -> dict[str, object]:
        text = normalize_text(summary)
        urgency, urgency_score = _pick(
            _scores(text, _URGENCY_PATTERNS, _URGENCY_WEIGHTS), URGENCY_LABELS, "routine"
        )
        category_order = CATEGORY_LABELS[:-1]
        category, category_score = _pick(
            _scores(text, _CATEGORY_PATTERNS, {}), category_order, "other"
        )
        return _result(
            urgency,
            urgency_score,
            category,
            category_score,
            declared_type,
            self.provider,
            self.model_name,
        )

    def warm_up(self) -> None:
        """Nothing to load."""


def _load_zero_shot_pipeline(model_name: str, device: int) -> Callable[..., Any]:
    """Import transformers only when the Hugging Face provider is actually used."""
    from transformers import pipeline

    return pipeline("zero-shot-classification", model=model_name, device=device)


class ZeroShotTriage:
    """Hugging Face zero-shot NLI classifier, loaded lazily and shared across threads."""

    provider = "huggingface"

    def __init__(
        self,
        model_name: str = DEFAULT_ZERO_SHOT_MODEL,
        *,
        device: int = -1,
        loader: Callable[[str, int], Callable[..., Any]] = _load_zero_shot_pipeline,
        fallback: KeywordTriage | None = None,
    ) -> None:
        self.model_name = model_name
        self._device = device
        self._loader = loader
        self._pipeline: Callable[..., Any] | None = None
        self._lock = threading.Lock()
        self._fallback = fallback or KeywordTriage()

    def warm_up(self) -> None:
        if self._pipeline is None:
            with self._lock:
                if self._pipeline is None:
                    self._pipeline = self._loader(self.model_name, self._device)

    def _top(self, text: str, hypotheses: dict[str, str]) -> tuple[str, float]:
        assert self._pipeline is not None
        by_hypothesis = {hypothesis: label for label, hypothesis in hypotheses.items()}
        output = self._pipeline(
            text,
            candidate_labels=list(hypotheses.values()),
            hypothesis_template="This event is {}.",
            multi_label=False,
        )
        label = by_hypothesis[output["labels"][0]]
        return label, float(output["scores"][0])

    def classify(self, summary: str, declared_type: str) -> dict[str, object]:
        text = normalize_text(summary, MAX_MODEL_CHARS)
        if not any(char.isalnum() for char in text):
            return self._fallback.classify(summary, declared_type)
        try:
            self.warm_up()
            urgency, urgency_score = self._top(text, _URGENCY_HYPOTHESES)
            category, category_score = self._top(text, _CATEGORY_HYPOTHESES)
        except Exception as error:  # Never fail intake on a model problem; say what ran instead.
            logger.warning("Zero-shot triage failed, using keyword rules: %s", type(error).__name__)
            return self._fallback.classify(summary, declared_type)
        return _result(
            urgency,
            urgency_score,
            category,
            category_score,
            declared_type,
            self.provider,
            self.model_name,
        )


def build_triage() -> KeywordTriage | ZeroShotTriage:
    """Triage provider from TRIAGE_PROVIDER (keyword or huggingface) and TRIAGE_MODEL."""
    provider = os.getenv("TRIAGE_PROVIDER", "").strip().lower() or "keyword"
    if provider not in TRIAGE_PROVIDERS:
        raise ValueError(f"TRIAGE_PROVIDER must be one of: {', '.join(TRIAGE_PROVIDERS)}")
    if provider == "huggingface":
        return ZeroShotTriage(os.getenv("TRIAGE_MODEL", "").strip() or DEFAULT_ZERO_SHOT_MODEL)
    return KeywordTriage()
