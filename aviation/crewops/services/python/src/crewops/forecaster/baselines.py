"""The two references the graph model must beat: delay propagation along the rotation, and quantile gradient
boosting on the same tabular features without the graph."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from crewops.forecaster.model import QUANTILES

# Used only when no fitted bundle exists (the service's fallback); residual quantiles in minutes.
DEFAULT_OFFSETS = (-9.0, -3.0, 25.0)


class PropagationBaseline:
    """p50 = max(0, previous leg's best-known arrival delay - turn slack); p10/p90 from training residuals."""

    def __init__(self, offsets: dict[int, tuple[float, float, float]] | None = None) -> None:
        self.offsets: dict[int, tuple[float, float, float]] = dict(offsets or {})

    def fit(self, frame: pd.DataFrame) -> PropagationBaseline:
        point = frame["prop_point"].to_numpy(dtype=float)
        resid = frame["y"].to_numpy(dtype=float) - point
        horizons = frame["horizon_min"].to_numpy()
        for h in np.unique(horizons):
            r = resid[(horizons == h) & np.isfinite(resid)]
            if len(r):
                self.offsets[int(h)] = tuple(float(v) for v in np.quantile(r, QUANTILES))
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        point = frame["prop_point"].to_numpy(dtype=float)
        horizons = frame["horizon_min"].to_numpy()
        off = np.array([self.offsets.get(int(h), DEFAULT_OFFSETS) for h in horizons], dtype=float).reshape(-1, 3)
        return np.sort(point[:, None] + off, axis=1)

    def to_dict(self) -> dict:
        return {"offsets": {str(k): list(v) for k, v in self.offsets.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> PropagationBaseline:
        return cls({int(k): tuple(v) for k, v in d.get("offsets", {}).items()})


class HGBBaseline:
    """One HistGradientBoostingRegressor with quantile loss per quantile."""

    def __init__(
        self,
        max_iter: int = 300,
        learning_rate: float = 0.08,
        max_leaf_nodes: int = 31,
        min_samples_leaf: int = 100,
        seed: int = 0,
    ) -> None:
        self.params = {
            "max_iter": max_iter,
            "learning_rate": learning_rate,
            "max_leaf_nodes": max_leaf_nodes,
            "min_samples_leaf": min_samples_leaf,
        }
        self.seed = seed
        self.models: list[HistGradientBoostingRegressor] = []

    def fit(self, x: np.ndarray, y: np.ndarray) -> HGBBaseline:
        ok = np.isfinite(y)
        self.models = []
        for q in QUANTILES:
            model = HistGradientBoostingRegressor(
                loss="quantile",
                quantile=q,
                early_stopping=True,
                validation_fraction=0.1,
                n_iter_no_change=20,
                random_state=self.seed,
                **self.params,
            )
            self.models.append(model.fit(x[ok], y[ok]))
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        if not self.models:
            raise RuntimeError("HGBBaseline.fit must run before predict")
        return np.sort(np.stack([m.predict(x) for m in self.models], axis=1), axis=1)
