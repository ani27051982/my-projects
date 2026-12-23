"""Split conformal calibration per horizon (conformalised quantile regression).

On the calibration month the score of a leg is how far its actual delay falls outside [p10, p90]
(negative when inside). The adjustment for a horizon is the ceil((n + 1) * 0.8) / n empirical quantile of
the scores; p10 moves down and p90 moves up by it (or inwards when it is negative). p50 is unchanged and the
quantiles never cross.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import math

import numpy as np


class ConformalAdjuster:
    def __init__(self, target: float = 0.8, offsets: dict[int, float] | None = None) -> None:
        self.target = target
        self.offsets: dict[int, float] = dict(offsets or {})

    def fit(self, pred: np.ndarray, y: np.ndarray, horizons: np.ndarray) -> ConformalAdjuster:
        ok = np.isfinite(y)
        scores = np.maximum(pred[:, 0] - y, y - pred[:, 2])
        for h in np.unique(horizons[ok]):
            s = scores[ok & (horizons == h)]
            level = min(1.0, math.ceil((len(s) + 1) * self.target) / len(s))
            self.offsets[int(h)] = float(np.quantile(s, level, method="higher"))
        return self

    def apply(self, pred: np.ndarray, horizons: np.ndarray) -> np.ndarray:
        q = np.array([self.offsets.get(int(h), 0.0) for h in horizons], dtype=float)
        out = np.array(pred, dtype=float, copy=True)
        out[:, 0] = np.minimum(out[:, 0] - q, out[:, 1])
        out[:, 2] = np.maximum(out[:, 2] + q, out[:, 1])
        return out

    def to_dict(self) -> dict:
        return {"target": self.target, "offsets": {str(k): v for k, v in self.offsets.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> ConformalAdjuster:
        return cls(d.get("target", 0.8), {int(k): float(v) for k, v in d.get("offsets", {}).items()})
