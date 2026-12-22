# Author: Animesh Kumar Dubey
import os
from pathlib import Path

import pytest

from ai_risk.model import AdditiveModel

os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="session")
def released_model() -> AdditiveModel:
    """The model that ships with the service."""
    return AdditiveModel.from_json((ROOT / "models/risk_model.json").read_text(encoding="utf-8"))


def session(**changes) -> dict:
    """Totals of an uneventful 20 minute session with every signal on."""
    return {
        "windows": 80,
        "observed_seconds": 1200,
        "duration_seconds": 1200,
        "focus_loss_count": 1,
        "focus_away_seconds": 3,
        "fullscreen_exit_count": 0,
        "paste_count": 0,
        "network_drop_count": 0,
        "camera_seconds": 1200,
        "face_missing_seconds": 6,
        "multiple_faces_seconds": 0,
        "gaze_away_seconds": 40,
        "low_light_seconds": 0,
        "microphone_seconds": 1200,
        "voice_seconds": 5,
        "typing_seconds": 400,
        "typing_rhythm_shift": 1.2,
        **changes,
    }


ALL_SIGNALS = ["browser", "camera", "microphone", "keystrokes"]
