"""Turn session totals into model features. Author: Animesh Kumar Dubey.

Serving, training and the lakehouse job all use `feature_matrix`, so a feature means the same
thing everywhere. Features are rates and shares, so a long exam does not look worse than a short
one. A feature whose signal is off, or that has too little reliable data, is masked: the student
is never scored on something that was not measured.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

SignalName = Literal["browser", "camera", "microphone", "keystrokes"]
OPTIONAL_SIGNALS: tuple[SignalName, ...] = ("camera", "microphone", "keystrokes")

MIN_RELIABLE_SECONDS = 60.0
"""Below this much reliable data a feature is masked."""
RATE_FLOOR_SECONDS = 300.0
"""Rates are taken over at least this long, so one early event is not a high rate."""
MIN_OBSERVED_SECONDS = 120.0
"""No session is sent to a person before this much of it has been observed."""


@dataclass(frozen=True)
class Feature:
    name: str
    signal: SignalName
    unit: Literal["share", "rate", "level"]
    upper: float  # larger values count the same as this one
    label: str  # {} is replaced by the measured amount

    def describe(self, value: float, minutes: float) -> str:
        """Say in plain words what was measured in these minutes, without judging it."""
        if self.unit == "share":
            return self.label.format(f"{100 * value:.0f}%")
        if self.unit == "level":
            return self.label.format(f"{value:.1f}")
        times, whole = round(value * minutes), round(minutes)
        return self.label.format(
            f"{times} time{'' if times == 1 else 's'} in {whole} minute{'' if whole == 1 else 's'}"
        )


_OF_CAMERA = "for about {} of the usable camera time"
FEATURES: tuple[Feature, ...] = (
    Feature(
        "focus_loss_per_min",
        "browser",
        "rate",
        3.0,
        "Left the exam window {}",
    ),
    Feature(
        "focus_away_share",
        "browser",
        "share",
        0.5,
        "Was outside the exam window for about {} of the time",
    ),
    Feature(
        "fullscreen_exit_per_min",
        "browser",
        "rate",
        1.0,
        "Left full screen {}",
    ),
    Feature(
        "paste_per_min",
        "browser",
        "rate",
        1.0,
        "Pasted text into answers {}",
    ),
    Feature("face_missing_share", "camera", "share", 0.6, f"No face was seen {_OF_CAMERA}"),
    Feature(
        "multiple_faces_share",
        "camera",
        "share",
        0.4,
        f"More than one face was seen {_OF_CAMERA}",
    ),
    Feature("gaze_away_share", "camera", "share", 0.7, f"Looked away from the screen {_OF_CAMERA}"),
    Feature("voice_share", "microphone", "share", 0.6, "Speech was heard for about {} of the time"),
    Feature(
        "typing_rhythm_shift",
        "keystrokes",
        "level",
        10.0,
        "Typing rhythm changed during the exam (largest change {} on a scale of 0 to 10)",
    ),
)
FEATURE_NAMES: tuple[str, ...] = tuple(feature.name for feature in FEATURES)

Seconds = Annotated[float, Field(ge=0, le=1e7, allow_inf_nan=False)]
Count = Annotated[int, Field(ge=0, le=10_000_000)]


class Session(BaseModel):
    """Totals of all windows so far, as in docs/api-contracts.md. Unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore")

    windows: Count = 0
    observed_seconds: Seconds
    focus_loss_count: Count = 0
    focus_away_seconds: Seconds = 0
    fullscreen_exit_count: Count = 0
    paste_count: Count = 0
    network_drop_count: Count = 0
    camera_seconds: Seconds = 0
    face_missing_seconds: Seconds = 0
    multiple_faces_seconds: Seconds = 0
    gaze_away_seconds: Seconds = 0
    low_light_seconds: Seconds = 0
    microphone_seconds: Seconds = 0
    voice_seconds: Seconds = 0
    typing_seconds: Seconds = 0
    typing_rhythm_shift: Annotated[float, Field(ge=0, le=10, allow_inf_nan=False)] = 0


TOTAL_FIELDS: tuple[str, ...] = tuple(name for name in Session.model_fields if name != "windows")


def reliable_camera_seconds(totals: Mapping[str, np.ndarray]) -> np.ndarray:
    return np.maximum(totals["camera_seconds"] - totals["low_light_seconds"], 0.0)


def feature_matrix(
    totals: Mapping[str, np.ndarray],
    active: Mapping[str, np.ndarray],
    floor: float = RATE_FLOOR_SECONDS,
) -> tuple[np.ndarray, np.ndarray]:
    """Return feature values and their mask, both shaped (..., number of features).

    `totals` holds the session fields and `active` one boolean per optional signal. The totals
    do not say which camera readings were taken in poor light, so poor light gets the benefit
    of the doubt twice: it is taken off the time looked at and off each camera reading.

    Rates and shares are taken over at least `floor` seconds. The model needs the default. With
    MIN_RELIABLE_SECONDS they are the real ones, since shorter readings are masked anyway.
    """
    observed = np.asarray(totals["observed_seconds"], dtype=float)
    camera = reliable_camera_seconds(totals)
    minutes = np.maximum(observed, floor) / 60.0

    def camera_share(field: str) -> np.ndarray:
        reliable = np.maximum(totals[field] - totals["low_light_seconds"], 0.0)
        return reliable / np.maximum(camera, floor)

    columns = {
        "focus_loss_per_min": totals["focus_loss_count"] / minutes,
        "focus_away_share": totals["focus_away_seconds"] / (minutes * 60.0),
        "fullscreen_exit_per_min": totals["fullscreen_exit_count"] / minutes,
        "paste_per_min": totals["paste_count"] / minutes,
        "face_missing_share": camera_share("face_missing_seconds"),
        "multiple_faces_share": camera_share("multiple_faces_seconds"),
        "gaze_away_share": camera_share("gaze_away_seconds"),
        "voice_share": totals["voice_seconds"] / np.maximum(totals["microphone_seconds"], floor),
        "typing_rhythm_shift": totals["typing_rhythm_shift"],
    }
    usable = {
        "browser": observed >= MIN_RELIABLE_SECONDS,
        "camera": active["camera"] & (camera >= MIN_RELIABLE_SECONDS),
        "microphone": active["microphone"] & (totals["microphone_seconds"] >= MIN_RELIABLE_SECONDS),
        "keystrokes": active["keystrokes"] & (totals["typing_seconds"] >= MIN_RELIABLE_SECONDS),
    }
    mask = np.stack(
        [np.broadcast_to(usable[feature.signal], observed.shape) for feature in FEATURES], axis=-1
    )
    values = np.stack([np.asarray(columns[name], dtype=float) for name in FEATURE_NAMES], axis=-1)
    return np.where(mask, values, 0.0), mask


def session_arrays(
    session: Session, active_signals: Sequence[str]
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """One session in the array form that `feature_matrix` takes."""
    totals = {name: np.asarray(getattr(session, name), dtype=float) for name in TOTAL_FIELDS}
    active = {name: np.asarray(name in active_signals) for name in OPTIONAL_SIGNALS}
    return totals, active


def data_quality(session: Session, active_signals: Sequence[str]) -> list[dict[str, str]]:
    """Plain notes on what the score could not see. None of them raises the score."""
    notes: list[dict[str, str]] = []

    def note(code: str, message: str) -> None:
        notes.append({"code": code, "message": message})

    if session.observed_seconds < MIN_OBSERVED_SECONDS:
        note(
            "short_observation",
            "Less than two minutes were observed, which is too little to ask for a review.",
        )
    if "camera" in active_signals:
        if session.camera_seconds < 0.5 * session.observed_seconds:
            note("camera_unavailable", "The camera gave no readings for most of the exam.")
        if session.low_light_seconds > 0.1 * session.camera_seconds:
            percent = round(100 * min(1, session.low_light_seconds / session.camera_seconds))
            note(
                "low_light",
                f"Poor light for {percent}% of the camera time. That time was not counted.",
            )
    if session.network_drop_count >= 3:
        note(
            "network_drops",
            f"The connection dropped {session.network_drop_count} times, "
            "so some measurements may be missing.",
        )
    names = {"camera": "camera", "microphone": "microphone", "keystrokes": "typing rhythm"}
    for signal in OPTIONAL_SIGNALS:
        if signal not in active_signals:
            note(
                f"{signal}_off",
                f"The {names[signal]} signal was not used. This does not count against the "
                "student.",
            )
    return notes
