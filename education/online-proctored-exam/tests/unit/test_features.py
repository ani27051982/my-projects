# Author: Animesh Kumar Dubey
import pytest
from pydantic import ValidationError

from ai_risk.features import (
    FEATURE_NAMES,
    FEATURES,
    Session,
    data_quality,
    feature_matrix,
    session_arrays,
)
from tests.conftest import ALL_SIGNALS, session

pytestmark = pytest.mark.unit


def features(active=ALL_SIGNALS, **changes):
    values, mask = feature_matrix(*session_arrays(Session(**session(**changes)), active))
    return dict(zip(FEATURE_NAMES, values.tolist(), strict=True)), dict(
        zip(FEATURE_NAMES, mask.tolist(), strict=True)
    )


def test_features_are_rates_and_shares():
    values, mask = features(
        focus_loss_count=10,
        focus_away_seconds=120,
        fullscreen_exit_count=4,
        paste_count=2,
        face_missing_seconds=60,
        multiple_faces_seconds=30,
        gaze_away_seconds=300,
        voice_seconds=240,
        typing_rhythm_shift=2.5,
    )
    assert values == pytest.approx(
        {
            "focus_loss_per_min": 0.5,
            "focus_away_share": 0.1,
            "fullscreen_exit_per_min": 0.2,
            "paste_per_min": 0.1,
            "face_missing_share": 0.05,
            "multiple_faces_share": 0.025,
            "gaze_away_share": 0.25,
            "voice_share": 0.2,
            "typing_rhythm_shift": 2.5,
        }
    )
    assert all(mask.values())


def test_a_longer_exam_with_the_same_habits_gives_the_same_features():
    totals = session(focus_loss_count=6, gaze_away_seconds=100)
    double = {
        name: value if name == "typing_rhythm_shift" else 2 * value
        for name, value in totals.items()
    }
    assert features(**double) == features(**totals)


def test_one_early_event_is_not_a_high_rate():
    values, _ = features(observed_seconds=60, focus_loss_count=1)
    assert values["focus_loss_per_min"] == pytest.approx(0.2)


def test_poor_light_never_counts_against_the_student():
    bright, _ = features(face_missing_seconds=300, gaze_away_seconds=300)
    dim, _ = features(face_missing_seconds=300, gaze_away_seconds=300, low_light_seconds=250)
    for name in ("face_missing_share", "gaze_away_share"):
        assert dim[name] < bright[name]


@pytest.mark.parametrize(
    ("active", "changes", "masked"),
    [
        (["browser", "microphone", "keystrokes"], {"gaze_away_seconds": 900}, "camera"),
        (["browser", "camera", "keystrokes"], {"voice_seconds": 900}, "microphone"),
        (["browser", "camera", "microphone"], {"typing_rhythm_shift": 9}, "keystrokes"),
        (ALL_SIGNALS, {"low_light_seconds": 1150, "face_missing_seconds": 1200}, "camera"),
        (ALL_SIGNALS, {"microphone_seconds": 59, "voice_seconds": 59}, "microphone"),
        (ALL_SIGNALS, {"typing_seconds": 20, "typing_rhythm_shift": 9}, "keystrokes"),
        (ALL_SIGNALS, {"observed_seconds": 45, "focus_loss_count": 30}, "browser"),
    ],
)
def test_signals_that_are_off_or_thin_are_masked(active, changes, masked):
    values, mask = features(active, **changes)
    for feature in FEATURES:
        assert mask[feature.name] is (feature.signal != masked)
        if feature.signal == masked:
            assert values[feature.name] == 0


def codes(active=ALL_SIGNALS, **changes):
    return {n["code"]: n["message"] for n in data_quality(Session(**session(**changes)), active)}


def test_data_quality_is_silent_for_a_good_session():
    assert codes() == {}


def test_data_quality_notes():
    assert set(codes(observed_seconds=119, camera_seconds=119)) == {"short_observation"}
    assert set(codes(camera_seconds=0)) == {"camera_unavailable"}
    assert "30% of the camera time" in codes(low_light_seconds=360)["low_light"]
    assert "dropped 3 times" in codes(network_drop_count=3)["network_drops"]
    off = codes(["browser"], camera_seconds=0, low_light_seconds=0)
    assert set(off) == {"camera_off", "microphone_off", "keystrokes_off"}
    assert all("does not count against the student" in message for message in off.values())


@pytest.mark.parametrize(
    "changes",
    [
        {"focus_loss_count": -1},
        {"voice_seconds": float("nan")},
        {"voice_seconds": float("inf")},
        {"typing_rhythm_shift": 11},
        {"paste_count": 10**20},
    ],
)
def test_impossible_totals_are_refused(changes):
    with pytest.raises(ValidationError):
        Session(**session(**changes))


def test_descriptions_state_the_amount():
    by_name = {feature.name: feature for feature in FEATURES}
    assert by_name["gaze_away_share"].describe(0.344, 20) == (
        "Looked away from the screen for about 34% of the usable camera time"
    )
    assert by_name["focus_loss_per_min"].describe(0.5, 20) == (
        "Left the exam window 10 times in 20 minutes"
    )
    assert by_name["paste_per_min"].describe(1 / 1.25, 1.25) == (
        "Pasted text into answers 1 time in 1 minute"
    )
    assert "largest change 4.2" in by_name["typing_rhythm_shift"].describe(4.2, 20)
