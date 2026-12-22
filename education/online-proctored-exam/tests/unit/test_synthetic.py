# Author: Animesh Kumar Dubey
import numpy as np
import pytest

from ai_risk.features import FEATURE_NAMES, TOTAL_FIELDS, feature_matrix
from ai_risk.synthetic import HONEST, VIOLATIONS, WINDOW_SECONDS, simulate

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def sessions():
    return simulate(4000, seed=5)


def test_the_seed_decides_everything(sessions):
    again, other = simulate(4000, seed=5), simulate(4000, seed=6)
    for name, values in sessions.windows.items():
        np.testing.assert_array_equal(values, again.windows[name])
    assert (sessions.violation != other.violation).any()


def test_windows_keep_to_the_contract(sessions):
    assert set(sessions.windows) == set(TOTAL_FIELDS)
    for name, values in sessions.windows.items():
        limit = 100 if name.endswith("_count") else WINDOW_SECONDS
        limit = 10 if name == "typing_rhythm_shift" else limit
        assert values.min() >= 0, name
        assert values.max() <= limit, name
    for signal, field in (
        ("camera", "camera_seconds"),
        ("microphone", "microphone_seconds"),
        ("keystrokes", "typing_seconds"),
    ):
        assert (sessions.windows[field][~sessions.active[signal]] == 0).all()


def test_labels_follow_behaviour_and_every_kind_occurs(sessions):
    assert set(np.unique(sessions.behaviour)) == set(VIOLATIONS) | set(HONEST)
    np.testing.assert_array_equal(np.isin(sessions.behaviour, VIOLATIONS), sessions.violation)
    assert 0.08 < sessions.violation.mean() < 0.12


def test_running_totals_end_at_the_totals(sessions):
    running, totals = sessions.running_totals(), sessions.totals()
    for name, values in running.items():
        assert (np.diff(values, axis=1) >= 0).all(), name
        np.testing.assert_array_equal(values[:, -1], totals[name])


def test_measurement_error_differs_by_group_but_groups_are_no_features(sessions):
    totals = sessions.totals()
    light = sessions.groups["lighting"] == "good"
    camera = sessions.active["camera"] & ~sessions.violation & light
    missing = totals["face_missing_seconds"] / np.maximum(totals["camera_seconds"], 1)
    darker = sessions.groups["skin_tone"] == "monk_7_10"
    lighter = sessions.groups["skin_tone"] == "monk_1_3"
    assert missing[camera & darker].mean() > 2 * missing[camera & lighter].mean()
    assert not set(sessions.groups) & set(FEATURE_NAMES)
    values, mask = feature_matrix(totals, sessions.active)
    assert values.shape == mask.shape == (4000, len(FEATURE_NAMES))
