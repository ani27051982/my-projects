# Author: Animesh Kumar Dubey
"""Off-policy evaluation in NumPy.

Every logged decision stores the probability the live policy gave each allowed
route. With that, we can estimate how a new policy would have done on the same
traffic without letting it touch real money:

- IPS reweights each logged reward by new-policy probability / logged probability.
- SNIPS normalises those weights, trading a little bias for much lower variance.
- Doubly robust (DR) starts from a reward model's prediction for every route and
  corrects it with the IPS-weighted error on the route actually taken. A route
  that the live policy could not choose counts as a failure (without_guesses).

Bootstrap resampling gives a confidence interval; a candidate policy is promoted
only if the lower bound of its DR estimate beats the live policy's value.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.rewards import FAILURE_PENALTY


@dataclass(frozen=True)
class LoggedBatch:
    """n logged decisions over at most k routes each (unused slots masked out).

    target_probs: new policy's probabilities, shape (n, k)
    logged_action: index of the route the live policy chose, shape (n,)
    logged_prob: probability the live policy gave that route, shape (n,)
    reward: observed reward, shape (n,)
    q_hat: reward model's prediction for every route, shape (n, k)
    """

    target_probs: np.ndarray
    logged_action: np.ndarray
    logged_prob: np.ndarray
    reward: np.ndarray
    q_hat: np.ndarray

    def weights(self) -> np.ndarray:
        rows = np.arange(len(self.reward))
        return self.target_probs[rows, self.logged_action] / self.logged_prob


def without_guesses(q_hat: np.ndarray, logged_probs: np.ndarray) -> np.ndarray:
    """The reward model's predictions, with a failure where the log can say nothing.

    A route that the live policy could not choose has no logged result, so nothing corrects the
    prediction for it. A candidate that wants such a route must not win on its own guess.
    """
    return np.where(logged_probs > 0, q_hat, -FAILURE_PENALTY)


def ips(batch: LoggedBatch) -> float:
    return float(np.mean(batch.weights() * batch.reward))


def snips(batch: LoggedBatch) -> float:
    w = batch.weights()
    total = w.sum()
    return float((w * batch.reward).sum() / total) if total > 0 else 0.0


def doubly_robust(batch: LoggedBatch) -> float:
    return float(np.mean(_dr_terms(batch)))


def _dr_terms(batch: LoggedBatch) -> np.ndarray:
    rows = np.arange(len(batch.reward))
    direct = (batch.target_probs * batch.q_hat).sum(axis=1)
    correction = batch.weights() * (batch.reward - batch.q_hat[rows, batch.logged_action])
    return direct + correction


def bootstrap_ci(
    values: np.ndarray, n_boot: int = 1000, alpha: float = 0.05, seed: int = 0
) -> tuple[float, float]:
    """Percentile interval of the mean, vectorised over all resamples at once."""
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(values), size=(n_boot, len(values)))
    means = values[idx].mean(axis=1)
    lo, hi = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return float(lo), float(hi)


@dataclass(frozen=True)
class PolicyEstimate:
    ips: float
    snips: float
    dr: float
    dr_low: float
    dr_high: float

    def as_dict(self) -> dict[str, float]:
        return {k: round(v, 5) for k, v in self.__dict__.items()}


def evaluate(batch: LoggedBatch, n_boot: int = 1000, seed: int = 0) -> PolicyEstimate:
    terms = _dr_terms(batch)
    lo, hi = bootstrap_ci(terms, n_boot=n_boot, seed=seed)
    return PolicyEstimate(ips(batch), snips(batch), float(terms.mean()), lo, hi)


def promote(candidate: PolicyEstimate, live_value: float) -> bool:
    """Promote only when we are confident the candidate is better than live."""
    return candidate.dr_low > live_value
