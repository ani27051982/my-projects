# Author: Animesh Kumar Dubey
import json
import math

import numpy as np
import pytest

from ai_risk.features import (
    FEATURE_NAMES,
    FEATURES,
    OPTIONAL_SIGNALS,
    Session,
    feature_matrix,
    session_arrays,
)
from ai_risk.model import (
    AdditiveModel,
    RulesModel,
    build_signal,
    load_model,
    model_info,
)
from tests.conftest import ALL_SIGNALS, ROOT, session

pytestmark = pytest.mark.unit
MODEL_FILE = ROOT / "models/risk_model.json"


def signal(model, active=ALL_SIGNALS, **changes):
    return build_signal(model, "attempt-1", active, Session(**session(**changes)))


def test_a_quiet_session_asks_for_nothing(released_model):
    result = signal(released_model)
    assert result["score"] < 0.1
    assert result["requires_human_review"] is False
    assert result["reasons"] == []
    assert result["data_quality"] == []
    assert result["model_kind"] == "additive"
    assert result["observed_seconds"] == 1200


def test_strong_evidence_asks_for_a_review_with_reasons_largest_first(released_model):
    result = signal(
        released_model, multiple_faces_seconds=400, voice_seconds=300, focus_loss_count=12
    )
    assert result["requires_human_review"] is True
    amounts = [reason["contribution"] for reason in result["reasons"]]
    assert amounts == sorted(amounts, reverse=True)
    assert result["reasons"][0]["feature"] == "multiple_faces_share"
    assert result["reasons"][0]["label"] == (
        "More than one face was seen for about 33% of the usable camera time"
    )


def test_contributions_add_up_to_the_score_exactly(released_model):
    totals, active = session_arrays(
        Session(**session(focus_loss_count=20, paste_count=9, voice_seconds=200)), ALL_SIGNALS
    )
    added = released_model.contributions(*feature_matrix(totals, active))
    score = float(released_model.score(totals, active))
    assert math.log(score / (1 - score)) == pytest.approx(released_model.base + added.sum())
    shown = {r.feature: r.contribution for r in released_model.explain(totals, active)}
    for name, amount in shown.items():
        assert amount == added[FEATURE_NAMES.index(name)]


def test_nothing_measured_or_nothing_seen_adds_exactly_zero(released_model):
    zeros = np.zeros(len(FEATURES))
    everything = np.array([feature.upper for feature in FEATURES])
    on, off = np.ones(len(FEATURES), bool), np.zeros(len(FEATURES), bool)
    assert (released_model.contributions(zeros, on) == 0).all()
    assert (released_model.contributions(everything, off) == 0).all()


def test_more_of_a_risk_never_lowers_the_score(released_model):
    for i, feature in enumerate(FEATURES):
        values = np.zeros((500, len(FEATURES)))
        values[:, i] = np.linspace(0, 1.5 * feature.upper, 500)
        added = released_model.contributions(values, np.ones_like(values, bool))[:, i]
        assert (np.diff(added) >= 0).all(), feature.name


@pytest.mark.parametrize(
    "extreme", [{"gaze_away_seconds": 1200}, {"voice_seconds": 1200}, {"typing_rhythm_shift": 10}]
)
def test_eyes_voice_or_typing_alone_never_ask_for_a_review(released_model, extreme):
    nothing = dict.fromkeys(
        (
            "focus_loss_count",
            "focus_away_seconds",
            "face_missing_seconds",
            "gaze_away_seconds",
            "voice_seconds",
            "typing_rhythm_shift",
        ),
        0,
    )
    result = signal(released_model, **{**nothing, **extreme})
    assert result["score"] > signal(released_model, **nothing)["score"]
    assert result["requires_human_review"] is False


def test_one_extreme_measurement_is_not_certainty(released_model):
    assert signal(released_model, multiple_faces_seconds=1200)["score"] < 0.99


@pytest.mark.parametrize("switched_off", OPTIONAL_SIGNALS)
def test_switching_a_signal_off_never_raises_the_score(released_model, switched_off):
    busy = {
        "gaze_away_seconds": 500,
        "multiple_faces_seconds": 100,
        "voice_seconds": 500,
        "typing_rhythm_shift": 6,
    }
    remaining = [name for name in ALL_SIGNALS if name != switched_off]
    assert (
        signal(released_model, remaining, **busy)["score"] < signal(released_model, **busy)["score"]
    )


@pytest.mark.regression
def test_no_review_before_two_minutes_were_observed(released_model):
    busy = {"multiple_faces_seconds": 100, "focus_loss_count": 60, "paste_count": 30}
    short = {"observed_seconds": 119.9, "camera_seconds": 119.9}
    early = signal(released_model, **busy, **short)
    later = signal(released_model, **busy, observed_seconds=120, camera_seconds=120)
    assert early["score"] >= early["threshold"]
    assert early["requires_human_review"] is False
    assert later["requires_human_review"] is True


def test_rules_formula_and_reasons():
    result = signal(RulesModel(), focus_loss_count=5, face_missing_seconds=10)
    assert result["score"] == 0.3
    assert result["model_kind"] == "rules"
    assert [r["feature"] for r in result["reasons"]] == ["focus_loss_count", "face_missing_seconds"]
    assert result["reasons"][0]["label"] == "Left the exam window 5 times"
    crowded = signal(
        RulesModel(), focus_loss_count=0, face_missing_seconds=0, multiple_faces_seconds=8
    )
    assert crowded["score"] == 0.65
    assert crowded["requires_human_review"] is True


@pytest.mark.regression
def test_rules_score_is_capped_and_ignores_a_camera_that_is_off():
    assert signal(RulesModel(), focus_loss_count=500)["score"] == 1.0
    off = signal(
        RulesModel(),
        ["browser"],
        focus_loss_count=0,
        face_missing_seconds=900,
        multiple_faces_seconds=900,
    )
    assert off["score"] == 0
    assert off["reasons"] == []


def test_signal_ids_are_unique_unless_given(released_model):
    assert signal(released_model)["signal_id"] != signal(released_model)["signal_id"]


def change(**changes):
    def apply(data):
        data.update(changes)

    return apply


def curve(index, **changes):
    def apply(data):
        data["features"][index].update(changes)

    return apply


@pytest.mark.parametrize(
    "damage",
    [
        change(threshold=1.5),
        change(bias=None),
        change(calibration={"slope": -1, "intercept": 0}),
        lambda data: data["features"].pop(),
        lambda data: data["features"].reverse(),
        curve(0, values=[0.0, 1.0]),
        curve(0, grid=[0, 1], values=[0.5, 1.0]),
        curve(0, grid=[0, 0], values=[0, 1.0]),
        curve(0, grid=[0, 1, 2], values=[0, 1.0, 0.5]),
        curve(0, grid=[0, 1], values=[0, float("nan")]),
    ],
)
def test_a_damaged_model_file_means_rules(tmp_path, damage):
    data = json.loads(MODEL_FILE.read_text())
    assert isinstance(load_model(MODEL_FILE), AdditiveModel)
    damage(data)
    path = tmp_path / "model.json"
    path.write_text(json.dumps(data))
    assert isinstance(load_model(path), RulesModel)


def test_a_missing_or_unreadable_model_file_means_rules(tmp_path):
    assert load_model(tmp_path / "none.json").kind == "rules"
    (tmp_path / "bytes.json").write_bytes(b"\xff\xfe{")
    assert load_model(tmp_path / "bytes.json").kind == "rules"


def test_model_info(released_model):
    info = model_info(released_model)
    assert info["features"] == list(FEATURE_NAMES)
    assert info["evaluation"]["data"] == "synthetic"
    assert info["version"].startswith("additive-1.0.0-")


@pytest.mark.regression
def test_reasons_of_a_short_session_state_what_was_measured(released_model):
    """The model takes rates over five minutes or more. A person reads the real ones."""
    totals = session(
        observed_seconds=120,
        camera_seconds=120,
        low_light_seconds=6,
        multiple_faces_seconds=44,
        microphone_seconds=120,
        voice_seconds=48,
        paste_count=2,
    )
    signal = build_signal(released_model, "a", ALL_SIGNALS, Session(**totals))
    labels = {reason["feature"]: reason["label"] for reason in signal["reasons"]}
    assert labels["voice_share"] == "Speech was heard for about 40% of the time"
    assert "33% of the usable camera time" in labels["multiple_faces_share"]
    assert labels["paste_per_min"].endswith("2 times in 2 minutes")
    values = {reason["feature"]: reason["value"] for reason in signal["reasons"]}
    assert values["voice_share"] == 0.16  # what the model used
