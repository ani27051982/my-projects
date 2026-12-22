"""Seeded simulator of proctored exam sessions. Author: Animesh Kumar Dubey.

EVERYTHING HERE IS MADE UP. No student, picture or recording is behind these numbers. The rates
are assumptions written down below so that the training code, the fairness checks and the release
gate can be exercised end to end. A good result on this data says nothing about how accurate the
model would be on real exams. Replace it with approved, human-reviewed data before any real use.

A session is a run of 15 second windows with the same fields the browser sends. The label is the
simulated truth. The group columns (lighting, skin tone and so on) exist only to compare error
rates between groups and are never given to a model.
"""

from dataclasses import dataclass

import numpy as np

from ai_risk.features import OPTIONAL_SIGNALS

WINDOW_SECONDS = 15.0
FRAMES = 30  # two camera frames a second
MAX_WINDOWS = 160  # 40 minutes
VIOLATION_RATE = 0.10

VIOLATIONS = ("second_person", "notes_off_screen", "other_tab", "phone_help", "pasted_text")
HONEST = (
    "typical",
    "looks_away_to_think",
    "talks_to_self",
    "distracted_switcher",
    "family_walks_in",
    "takes_a_break",
    "drafts_elsewhere",
)
HONEST_SHARE = (0.62, 0.10, 0.08, 0.06, 0.06, 0.04, 0.04)

# Assumption: the face detector misses darker skin more often, as published audits of face
# analysis have found, and poor light makes every miss more likely. The sizes are invented.
SKIN_TONES = {"monk_1_3": (0.45, 0.010), "monk_4_6": (0.35, 0.015), "monk_7_10": (0.20, 0.040)}
LOW_LIGHT_MISS_FACTOR = 8.0


@dataclass(frozen=True)
class SyntheticSessions:
    windows: dict[str, np.ndarray]  # one (sessions, windows) array per field, 0 after the end
    active: dict[str, np.ndarray]
    violation: np.ndarray
    behaviour: np.ndarray
    groups: dict[str, np.ndarray]

    def running_totals(self) -> dict[str, np.ndarray]:
        """Session totals as they stood after every window, shaped (sessions, windows)."""
        return {
            name: np.maximum.accumulate(values, axis=1)
            if name == "typing_rhythm_shift"
            else np.cumsum(values, axis=1, dtype=np.float64)
            for name, values in self.windows.items()
        }

    def totals(self) -> dict[str, np.ndarray]:
        return {name: values[:, -1] for name, values in self.running_totals().items()}


def simulate(n: int, seed: int) -> SyntheticSessions:
    """Simulate `n` sessions. The same `n` and `seed` always give the same sessions."""
    rng = np.random.default_rng(seed)
    shape = (n, MAX_WINDOWS)

    violation = rng.random(n) < VIOLATION_RATE
    behaviour = np.where(
        violation, rng.choice(VIOLATIONS, n), rng.choice(HONEST, n, p=HONEST_SHARE)
    )
    groups = {
        "lighting": rng.choice(["good", "mixed", "poor"], n, p=[0.75, 0.17, 0.08]),
        "skin_tone": rng.choice(list(SKIN_TONES), n, p=[p for p, _ in SKIN_TONES.values()]),
        "camera_quality": rng.choice(["good", "poor"], n, p=[0.85, 0.15]),
        "disability": rng.choice(["none", "motor", "visual"], n, p=[0.90, 0.05, 0.05]),
        "noise": rng.choice(["quiet", "noisy"], n, p=[0.75, 0.25]),
        "network": rng.choice(["stable", "weak"], n, p=[0.85, 0.15]),
    }

    def per_session(low: float, high: float) -> np.ndarray:
        return rng.uniform(low, high, n)[:, None]

    def when(condition: np.ndarray, values: np.ndarray) -> np.ndarray:
        """`values` for the sessions that meet the condition and 0 for the others."""
        return np.where(condition[:, None], values, 0.0)

    def bursts(share: np.ndarray) -> np.ndarray:
        """Windows in which something happens, clustered in one stretch of the session."""
        start = rng.uniform(0.0, 0.5, n)[:, None] * length[:, None]
        stretch = (index >= start) & (index < start + 0.6 * length[:, None])
        return stretch & (rng.random(shape) < share)

    # Length. A few sessions end within minutes.
    length = rng.integers(40, MAX_WINDOWS + 1, n)
    length = np.where(rng.random(n) < 0.03, rng.integers(3, 13, n), length)
    index = np.arange(MAX_WINDOWS)[None, :]
    live = index < length[:, None]

    # What the student allows. Some students with a disability have a signal switched off for them.
    accommodated = rng.random(n) < 0.4
    active = {
        "camera": (rng.random(n) < 0.90) & ~(accommodated & (groups["disability"] == "visual")),
        "microphone": rng.random(n) < 0.75,
        "keystrokes": (rng.random(n) < 0.90) & ~(accommodated & (groups["disability"] == "motor")),
    }

    # What really happens in the room. Strength varies, so some violations leave little trace.
    is_ = {name: behaviour == name for name in VIOLATIONS + HONEST}
    act = bursts(per_session(0.15, 0.9))
    second_person = when(is_["second_person"], act * per_session(0.3, 1.0))
    second_person += when(is_["family_walks_in"], bursts(per_session(0.01, 0.06)) * 0.5)
    absent = when(
        is_["takes_a_break"], (index >= 20) & (index < 20 + rng.integers(2, 9, n)[:, None])
    )
    absent += when(is_["phone_help"], act * per_session(0.0, 0.3))
    looking_away = per_session(0.01, 0.08) * np.ones(shape)
    looking_away += when(is_["notes_off_screen"], act * per_session(0.3, 0.9))
    looking_away += when(is_["phone_help"] | is_["second_person"], act * per_session(0.1, 0.5))
    looking_away += when(is_["looks_away_to_think"], per_session(0.05, 0.25) * np.ones(shape))
    speaking = per_session(0.0, 0.01) * np.ones(shape)
    speaking += when(is_["phone_help"] | is_["second_person"], act * per_session(0.2, 0.7))
    speaking += when(is_["talks_to_self"], per_session(0.03, 0.20) * np.ones(shape))

    # Browser. A weak connection opens dialogs that take the focus for a moment.
    weak = groups["network"] == "weak"
    focus_rate = per_session(0.0, 0.03) * np.ones(shape)
    focus_rate += when(is_["other_tab"], act * per_session(0.3, 1.5))
    focus_rate += when(is_["pasted_text"], act * per_session(0.0, 0.5))
    focus_rate += when(is_["distracted_switcher"], per_session(0.03, 0.20) * np.ones(shape))
    focus_rate += when(is_["drafts_elsewhere"], per_session(0.02, 0.12) * np.ones(shape))
    focus_rate += when(weak, np.full(shape, 0.02))
    focus = rng.poisson(focus_rate)
    away_each = np.where(is_["other_tab"][:, None], per_session(3, 12), per_session(1, 4))
    focus_away = np.minimum(focus * away_each * rng.uniform(0.5, 1.5, shape), WINDOW_SECONDS)
    fullscreen = rng.binomial(focus, per_session(0.0, 0.3))
    paste_rate = per_session(0.0, 0.01) * np.ones(shape)
    paste_rate += when(is_["pasted_text"], act * per_session(0.1, 0.6))
    paste_rate += when(is_["other_tab"], act * per_session(0.0, 0.2))
    paste_rate += when(is_["drafts_elsewhere"], per_session(0.01, 0.06) * np.ones(shape))
    pastes = rng.poisson(paste_rate)
    drops = rng.poisson(when(weak, per_session(0.02, 0.10) * np.ones(shape)))

    # Camera, frame by frame: first the light, then what the detector makes of the room.
    light_share = np.select(
        [groups["lighting"] == "poor", groups["lighting"] == "mixed"],
        [rng.uniform(0.6, 1.0, n), rng.uniform(0.1, 0.5, n)],
        rng.uniform(0.0, 0.02, n),
    )[:, None]
    dark = rng.random(shape) < light_share
    miss = np.vectorize({name: rate for name, (_, rate) in SKIN_TONES.items()}.get)(
        groups["skin_tone"]
    )
    miss = miss * np.where(groups["camera_quality"] == "poor", 2.0, 1.0) * rng.gamma(4, 0.25, n)
    miss_rate = np.clip(
        miss[:, None] * np.where(dark, LOW_LIGHT_MISS_FACTOR, 1.0)
        + when(weak, np.full(shape, 0.01)),
        0,
        0.95,
    )
    gaze_error = np.where(groups["disability"] == "visual", rng.uniform(0.05, 0.45, n), 0.0)
    gaze_error += np.where(groups["disability"] == "motor", rng.uniform(0.0, 0.10, n), 0.0)
    gaze_error += np.where(groups["camera_quality"] == "poor", rng.uniform(0.0, 0.05, n), 0.0)
    missing = rng.binomial(FRAMES, 1 - (1 - np.clip(absent, 0, 1)) * (1 - miss_rate))
    gaze_rate = np.clip(looking_away + gaze_error[:, None] + 0.10 * dark, 0, 0.95)
    gaze = rng.binomial(FRAMES - missing, gaze_rate)
    many = rng.binomial(FRAMES, np.clip(second_person * (1 - miss_rate) + 0.0005, 0, 1))
    camera_on = active["camera"][:, None] & (rng.random(shape) > when(weak, np.full(shape, 0.08)))

    # Sound and typing. A noisy home is sometimes mistaken for speech.
    noise = np.where(groups["noise"] == "noisy", rng.uniform(0.02, 0.15, n), 0.005)[:, None]
    voice = rng.beta(2, 2, shape) * 2 * np.clip(speaking + noise, 0, 0.5) * WINDOW_SECONDS
    typing = rng.uniform(0, 10, shape) * (rng.random(shape) < 0.6)
    spread = np.where(groups["disability"] == "motor", 1.2, 0.7)[:, None]
    shift = np.abs(rng.normal(0, spread, shape))
    shift += when(is_["pasted_text"], act * per_session(0.5, 3.0))
    shift += when(is_["second_person"], act * per_session(0.0, 2.0))

    microphone_on = active["microphone"][:, None]
    keys_on = active["keystrokes"][:, None] & (typing > 2)
    seconds_per_frame = WINDOW_SECONDS / FRAMES
    raw = {
        "observed_seconds": np.full(shape, WINDOW_SECONDS),
        "focus_loss_count": focus,
        "focus_away_seconds": focus_away,
        "fullscreen_exit_count": fullscreen,
        "paste_count": pastes,
        "network_drop_count": drops,
        "camera_seconds": camera_on * WINDOW_SECONDS,
        "face_missing_seconds": camera_on * missing * seconds_per_frame,
        "multiple_faces_seconds": camera_on * many * seconds_per_frame,
        "gaze_away_seconds": camera_on * gaze * seconds_per_frame,
        "low_light_seconds": camera_on * dark * WINDOW_SECONDS,
        "microphone_seconds": microphone_on * WINDOW_SECONDS,
        "voice_seconds": microphone_on * np.minimum(voice, WINDOW_SECONDS),
        "typing_seconds": active["keystrokes"][:, None] * typing,
        "typing_rhythm_shift": keys_on * np.minimum(shift, 10.0),
    }
    windows = {name: np.where(live, values, 0).astype(np.float32) for name, values in raw.items()}
    assert set(active) == set(OPTIONAL_SIGNALS)
    return SyntheticSessions(windows, active, violation, behaviour, groups)
