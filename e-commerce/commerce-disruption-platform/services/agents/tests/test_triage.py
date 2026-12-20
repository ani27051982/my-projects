# Author: Animesh Kumar Dubey
"""Event triage: deterministic keyword rules and the zero-shot provider with a fake pipeline."""

import sys
import types

import pytest

from app.triage import (
    CATEGORY_LABELS,
    URGENCY_LABELS,
    KeywordTriage,
    ZeroShotTriage,
    _load_zero_shot_pipeline,
    build_triage,
    normalize_text,
)


@pytest.mark.parametrize(
    ("summary", "declared", "urgency", "category", "matches"),
    [
        (
            "Supplier S-17 moved the inbound shipment by 48 hours; port congestion.",
            "supplier_delay",
            "routine",
            "supplier_delay",
            True,
        ),
        (
            "Flooding closed the regional carrier hub; all parcel pickups halted immediately.",
            "supplier_delay",
            "urgent",
            "carrier_outage",
            False,
        ),
        (
            "FYI: the warehouse picking backlog is resolved and back to normal.",
            "warehouse_backlog",
            "informational",
            "warehouse_backlog",
            True,
        ),
        (
            "SKU-1 is out of stock at DC-1.",
            "inventory_shortage",
            "urgent",
            "inventory_shortage",
            True,
        ),
        ("Nothing to see.", "carrier_outage", "routine", "other", True),
    ],
)
def test_keyword_triage(summary, declared, urgency, category, matches):
    result = KeywordTriage().classify(summary, declared)
    assert result["urgency"] == urgency
    assert result["category"] == category
    assert result["category_matches_declared"] is matches
    assert result["provider"] == "keyword"
    assert result["model"] == "keyword-rules-v1"
    assert 0 < result["urgency_score"] <= 1
    assert 0 < result["category_score"] <= 1


@pytest.mark.parametrize(
    "summary",
    [
        "\x00\x01\x02",
        "💥" * 500,
        "Ｓｕｐｐｌｉｅｒ ＤＥＬＡＹ",
        "a" * 10_000,
        "((((" * 900,
        "\u202e",
    ],
)
def test_keyword_triage_never_fails_on_odd_text(summary):
    result = KeywordTriage().classify(summary, "supplier_delay")
    assert result["urgency"] in URGENCY_LABELS
    assert result["category"] in CATEGORY_LABELS


def test_normalize_text_folds_width_case_and_control_characters():
    assert normalize_text("Ｓｕｐｐｌｉｅｒ\x00\tDELAY\n") == "supplier delay"
    assert len(normalize_text("x" * 9_000)) == 4_000


class FakePipeline:
    """Returns the scores it was given for each hypothesis, highest first."""

    def __init__(self, preferences):
        self.preferences = preferences
        self.calls = []

    def __call__(self, text, candidate_labels, hypothesis_template, multi_label):
        self.calls.append((text, tuple(candidate_labels), hypothesis_template, multi_label))
        ranked = sorted(
            candidate_labels, key=lambda label: -self.preferences.get(label.split()[1], 0.01)
        )
        return {
            "labels": ranked,
            "scores": [self.preferences.get(label.split()[1], 0.01) for label in ranked],
        }


def zero_shot(preferences, loads=None):
    def loader(name, device):
        if loads is not None:
            loads.append((name, device))
        return FakePipeline(preferences)

    return ZeroShotTriage("fake/nli", loader=loader)


def test_zero_shot_maps_hypotheses_back_to_labels_and_loads_once():
    loads = []
    # Hypotheses read "an urgent ...", "a carrier ...": the second word identifies each one.
    triage = zero_shot({"urgent": 0.81, "carrier": 0.66}, loads)
    first = triage.classify("Carrier hub flooded.", "supplier_delay")
    triage.classify("Another event.", "carrier_outage")
    assert first == {
        "urgency": "urgent",
        "urgency_score": 0.81,
        "category": "carrier_outage",
        "category_score": 0.66,
        "category_matches_declared": False,
        "provider": "huggingface",
        "model": "fake/nli",
    }
    assert loads == [("fake/nli", -1)]
    calls = triage._pipeline.calls
    assert calls[0][2] == "This event is {}." and calls[0][3] is False


def test_zero_shot_falls_back_to_keywords_on_errors_and_empty_text():
    def broken(name, device):
        raise OSError("hub unreachable")

    triage = ZeroShotTriage("fake/nli", loader=broken)
    result = triage.classify("Carrier outage, parcels halted", "carrier_outage")
    assert result["provider"] == "keyword"
    assert result["category"] == "carrier_outage"
    empty = zero_shot({"urgent": 0.9}).classify(" \x00 💥 ", "supplier_delay")
    assert empty["provider"] == "keyword"


def test_build_triage_reads_environment(monkeypatch):
    monkeypatch.delenv("TRIAGE_PROVIDER", raising=False)
    assert isinstance(build_triage(), KeywordTriage)
    monkeypatch.setenv("TRIAGE_PROVIDER", "huggingface")
    monkeypatch.setenv("TRIAGE_MODEL", "MoritzLaurer/deberta-v3-base-zeroshot-v2.0")
    triage = build_triage()
    assert isinstance(triage, ZeroShotTriage)
    assert triage.model_name == "MoritzLaurer/deberta-v3-base-zeroshot-v2.0"
    monkeypatch.setenv("TRIAGE_PROVIDER", "openai")
    with pytest.raises(ValueError, match="TRIAGE_PROVIDER"):
        build_triage()


def test_keyword_warm_up_is_a_no_op():
    assert KeywordTriage().warm_up() is None


def test_transformers_is_imported_lazily(monkeypatch):
    module = types.ModuleType("transformers")
    module.pipeline = lambda task, model, device: (task, model, device)
    monkeypatch.setitem(sys.modules, "transformers", module)
    assert _load_zero_shot_pipeline("fake/nli", -1) == ("zero-shot-classification", "fake/nli", -1)
