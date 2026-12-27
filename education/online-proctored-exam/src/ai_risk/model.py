"""Score a session with NumPy only. Author: Animesh Kumar Dubey.

The additive model is a sum of one curve per feature, stored as lookup tables by train.py. What
each feature added to the score is therefore known exactly. If the model file is missing or
broken, the simple rules below are used instead and every signal says so in `model_kind`.
"""

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Protocol

import numpy as np
from pydantic import BaseModel, Field, ValidationError

from ai_risk.features import (
    FEATURE_NAMES,
    FEATURES,
    MIN_OBSERVED_SECONDS,
    MIN_RELIABLE_SECONDS,
    Session,
    data_quality,
    feature_matrix,
    session_arrays,
)

logger = logging.getLogger(__name__)
Arrays = Mapping[str, np.ndarray]

MIN_REASON = 0.1
"""Smaller additions to the score are left out of the reasons, since they say nothing useful."""


@dataclass(frozen=True)
class Reason:
    feature: str
    label: str
    value: float
    contribution: float


class RiskModel(Protocol):
    kind: ClassVar[str]
    version: str
    threshold: float
    feature_names: ClassVar[tuple[str, ...]]
    evaluation: dict[str, Any]

    def score(self, totals: Arrays, active: Arrays) -> np.ndarray: ...
    def explain(self, totals: Arrays, active: Arrays) -> list[Reason]: ...


class _Curve(BaseModel):
    name: str
    grid: list[float] = Field(min_length=2)
    values: list[float]


class _Calibration(BaseModel):
    slope: float = Field(gt=0, allow_inf_nan=False)
    intercept: float = Field(allow_inf_nan=False)


class _ModelFile(BaseModel):
    version: str = Field(min_length=1)
    bias: float = Field(allow_inf_nan=False)
    calibration: _Calibration
    threshold: float = Field(gt=0, lt=1)
    features: list[_Curve]
    evaluation: dict[str, Any] = {}


@dataclass(frozen=True)
class AdditiveModel:
    """log-odds = base + the sum of one non-decreasing curve per feature."""

    kind: ClassVar[str] = "additive"
    feature_names: ClassVar[tuple[str, ...]] = FEATURE_NAMES
    version: str
    threshold: float
    base: float
    curves: tuple[tuple[np.ndarray, np.ndarray], ...]
    evaluation: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, text: str) -> "AdditiveModel":
        """Read a model file. Raises ValueError when anything about it is not as promised."""
        data = _ModelFile.model_validate_json(text)
        if tuple(curve.name for curve in data.features) != FEATURE_NAMES:
            raise ValueError("the model was trained on other features")
        slope = data.calibration.slope
        curves = []
        for curve in data.features:
            grid, values = np.array(curve.grid), np.array(curve.values)
            if grid.shape != values.shape or not np.isfinite([grid, values]).all():
                raise ValueError(f"{curve.name}: the table is damaged")
            if grid[0] != 0 or values[0] != 0 or (np.diff(grid) <= 0).any():
                raise ValueError(f"{curve.name}: the table must start at 0 and go up")
            if (np.diff(values) < 0).any():
                raise ValueError(f"{curve.name}: more of a risk must never lower the score")
            curves.append((grid, slope * values))
        return cls(
            version=data.version,
            threshold=data.threshold,
            base=data.calibration.intercept + slope * data.bias,
            curves=tuple(curves),
            evaluation=data.evaluation,
        )

    def contributions(self, values: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """What each feature adds to the log-odds. Exactly 0 where masked or at value 0."""
        columns = [np.interp(values[..., i], *curve) for i, curve in enumerate(self.curves)]
        return np.where(mask, np.stack(columns, axis=-1), 0.0)

    def score(self, totals: Arrays, active: Arrays) -> np.ndarray:
        log_odds = self.base + self.contributions(*feature_matrix(totals, active)).sum(axis=-1)
        return 1.0 / (1.0 + np.exp(-log_odds))

    def explain(self, totals: Arrays, active: Arrays) -> list[Reason]:
        values, mask = feature_matrix(totals, active)
        added = self.contributions(values, mask)
        # The words are for people, who compare them with the timeline.
        measured, _ = feature_matrix(totals, active, floor=MIN_RELIABLE_SECONDS)
        minutes = float(totals["observed_seconds"]) / 60.0
        return [
            Reason(feature.name, feature.describe(real, minutes), float(value), float(amount))
            for feature, value, real, amount in zip(FEATURES, values, measured, added, strict=True)
            if amount >= MIN_REASON
        ]


@dataclass(frozen=True)
class RulesModel:
    """The hand-written formula the service started with, kept as the fallback.

    It counts events instead of rates, so it asks for far more needless reviews on long exams
    than the additive model. models/report.json has the comparison.
    """

    kind: ClassVar[str] = "rules"
    feature_names: ClassVar[tuple[str, ...]] = (
        "focus_loss_count",
        "face_missing_seconds",
        "multiple_faces_seconds",
    )
    version: str = "rules-0.2.0"
    threshold: float = 0.65
    evaluation: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def points(totals: Arrays, active: Arrays) -> list[np.ndarray]:
        return [
            0.04 * totals["focus_loss_count"],
            0.01 * totals["face_missing_seconds"] * active["camera"],
            0.65 * ((totals["multiple_faces_seconds"] >= 5) & active["camera"]),
        ]

    def score(self, totals: Arrays, active: Arrays) -> np.ndarray:
        return np.minimum(self.uncapped(totals, active), 1.0)

    def uncapped(self, totals: Arrays, active: Arrays) -> np.ndarray:
        return np.sum(self.points(totals, active), axis=0)

    def explain(self, totals: Arrays, active: Arrays) -> list[Reason]:
        labels = (
            "Left the exam window {:.0f} times",
            "No face was seen for {:.0f} seconds",
            "More than one face was seen for {:.0f} seconds",
        )
        return [
            Reason(name, label.format(totals[name]), float(totals[name]), float(points))
            for name, label, points in zip(
                self.feature_names, labels, self.points(totals, active), strict=True
            )
            if points > 0
        ]


def load_model(path: Path) -> RiskModel:
    try:
        return AdditiveModel.from_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError) as error:
        logger.error("model file not usable, using the rules instead: %s", type(error).__name__)
        return RulesModel()


def build_signal(
    model: RiskModel,
    attempt_id: str,
    active_signals: Sequence[str],
    session: Session,
    signal_id: str | None = None,
) -> dict[str, Any]:
    """Build the signal of docs/api-contracts.md: a request for a person to look, or not."""
    totals, active = session_arrays(session, active_signals)
    score = round(float(model.score(totals, active)), 4)
    reasons = sorted(model.explain(totals, active), key=lambda r: r.contribution, reverse=True)
    observed_enough = session.observed_seconds >= MIN_OBSERVED_SECONDS
    return {
        "signal_id": signal_id or str(uuid.uuid4()),
        "attempt_id": attempt_id,
        "model_version": model.version,
        "model_kind": model.kind,
        "score": score,
        "threshold": model.threshold,
        "requires_human_review": observed_enough and score >= model.threshold,
        "reasons": [
            {
                "feature": reason.feature,
                "label": reason.label,
                "value": round(reason.value, 4),
                "contribution": round(reason.contribution, 6),
            }
            for reason in reasons
        ],
        "data_quality": data_quality(session, active_signals),
        "observed_seconds": session.observed_seconds,
    }


def model_info(model: RiskModel) -> dict[str, Any]:
    return {
        "version": model.version,
        "kind": model.kind,
        "threshold": model.threshold,
        "features": list(model.feature_names),
        "evaluation": model.evaluation,
    }
