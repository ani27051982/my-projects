# Author: Animesh Kumar Dubey
"""Serving-time policy: a neural-linear contextual bandit run in pure NumPy.

Training happens in PyTorch (app/model.py). The trained network is exported to
a small .npz file and evaluated here with NumPy, so the serving image needs no
PyTorch and a decision takes well under a millisecond.

Decision rule (neural-linear Thompson sampling): the network predicts success,
cost and settlement time for each (context, route) pair, which give an expected
reward. Its last hidden layer is an embedding z, and a Bayesian linear model on
z describes how unsure we still are about that reward. Each draw from the
posterior adds a plausible correction to every route's expected reward, and we
pick the best route for that draw. Repeating the draw many times gives the
probability that each route would be chosen. Exploration shrinks by itself as
data grows. A small uniform share keeps every route that passes the safety filter
possible, which off-policy evaluation needs; a route that does not pass gets no
payouts, and app/ope.py gives a new model no credit for such a route.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.rewards import COST_WEIGHT, FAILURE_PENALTY, MAX_HOURS, TIME_WEIGHT


@dataclass
class Predictions:
    p_success: np.ndarray
    cost_bps: np.ndarray
    hours: np.ndarray

    def expected_reward(self) -> np.ndarray:
        value = 1.0 - COST_WEIGHT * self.cost_bps / 100.0
        value -= TIME_WEIGHT * np.minimum(self.hours, MAX_HOURS) / MAX_HOURS
        value = np.maximum(value, 0.0)
        return self.p_success * value - FAILURE_PENALTY * (1.0 - self.p_success)


@dataclass
class Decision:
    index: int
    propensities: np.ndarray
    predictions: Predictions
    explored: bool


@dataclass
class NeuralLinearPolicy:
    """Weights of the trained network plus the Bayesian posterior on its embedding."""

    weights: dict[str, np.ndarray]
    posterior_mean: np.ndarray
    posterior_cov: np.ndarray
    noise_var: float
    version: str
    metadata: dict = field(default_factory=dict)
    epsilon: float = 0.02
    samples: int = 256
    min_success: float = 0.2
    explore_margin: float = 0.15

    backend: object | None = None  # an app.onnx_runtime.OnnxNetwork, or None for NumPy

    # ---------------------------------------------------------------- network
    def forward(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Embedding and the three raw head outputs, in NumPy or ONNX Runtime."""
        if self.backend is not None:
            return self.backend.run(x)
        w = self.weights
        h = np.maximum(x @ w["w1"].T + w["b1"], 0.0)
        z = np.maximum(h @ w["w2"].T + w["b2"], 0.0)
        return (
            z,
            (z @ w["ws"].T + w["bs"]).ravel(),
            (z @ w["wc"].T + w["bc"]).ravel(),
            (z @ w["wh"].T + w["bh"]).ravel(),
        )

    def embed(self, x: np.ndarray) -> np.ndarray:
        return self.forward(x)[0]

    def raw_success(self, x: np.ndarray) -> np.ndarray:
        """Success probability straight from the network, before calibration."""
        return 1.0 / (1.0 + np.exp(-self.forward(x)[1]))

    def calibrate(self, p: np.ndarray) -> np.ndarray:
        """Isotonic calibration fitted by scikit-learn at training time, if present."""
        if "cal_x" not in self.weights:
            return p
        return np.interp(p, self.weights["cal_x"], self.weights["cal_y"])

    def predict(self, x: np.ndarray) -> Predictions:
        _, logit, cost, hours = self.forward(x)
        p_success = self.calibrate(1.0 / (1.0 + np.exp(-logit)))
        return Predictions(
            p_success,
            np.maximum(cost * 100.0, 0.0),
            np.logaddexp(0.0, hours) * MAX_HOURS,
        )

    # ------------------------------------------------------------ exploration
    def choice_probabilities(self, x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """Probability of choosing each row of x under Thompson sampling plus epsilon.

        Exploration is kept safe: a route gets probability only if the model
        gives it at least min_success chance of settling and its expected
        reward is within explore_margin of the best route. If no route passes,
        every route stays eligible.
        """
        n = x.shape[0]
        if n == 1:
            return np.ones(1)
        preds = self.predict(x)
        expected = preds.expected_reward()
        eligible = (preds.p_success >= self.min_success) & (
            expected >= expected.max() - self.explore_margin
        )
        if not eligible.any():
            eligible = np.ones(n, dtype=bool)
        z = self.embed(x)
        draws = rng.multivariate_normal(
            self.posterior_mean,
            self.noise_var * self.posterior_cov,
            size=self.samples,
            method="cholesky",
        )
        scores = expected[None, :] + draws @ z.T  # samples x routes
        scores[:, ~eligible] = -np.inf
        wins = np.bincount(np.argmax(scores, axis=1), minlength=n) / self.samples
        uniform = eligible / eligible.sum()
        return (1.0 - self.epsilon) * wins + self.epsilon * uniform

    def decide(self, x: np.ndarray, seed_key: str) -> Decision:
        """Choose one row of x. The same seed_key always gives the same choice."""
        rng = np.random.default_rng(_seed(seed_key))
        probs = self.choice_probabilities(x, rng)
        index = int(rng.choice(len(probs), p=probs / probs.sum()))
        preds = self.predict(x)
        greedy = int(np.argmax(probs))
        return Decision(index, probs, preds, explored=index != greedy)

    # ------------------------------------------------------------- persistence
    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            **{f"w_{k}": v for k, v in self.weights.items()},
            posterior_mean=self.posterior_mean,
            posterior_cov=self.posterior_cov,
            noise_var=np.array(self.noise_var),
            meta=np.array(json.dumps({"version": self.version, **self.metadata})),
        )

    @classmethod
    def load(cls, path: Path, epsilon: float = 0.02) -> NeuralLinearPolicy:
        data = np.load(path, allow_pickle=False)
        meta = json.loads(str(data["meta"]))
        weights = {k[2:]: data[k] for k in data.files if k.startswith("w_")}
        return cls(
            weights=weights,
            posterior_mean=data["posterior_mean"],
            posterior_cov=data["posterior_cov"],
            noise_var=float(data["noise_var"]),
            version=meta.pop("version"),
            metadata=meta,
            epsilon=epsilon,
        )


def _seed(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "little")
