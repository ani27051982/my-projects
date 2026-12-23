"""Delay path sampling: a piecewise-linear quantile function with tails, and an airport-hour copula.

Each leg's forecast gives p10, p50 and p90. Between them the quantile function is linear; below p10
it continues at half the lower slope (early departures are bounded), and above p90 it has an
exponential tail whose scale matches the p50-to-p90 spread, because delays have a long right tail.
Legs that depart from the same airport in the same hour share a standard-normal shock through a
Gaussian copula, so a thunderstorm moves all of them together.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import hashlib
import math

import numpy as np

LN5 = math.log(5.0)
U_EPS = 1e-6


def erf(x: np.ndarray) -> np.ndarray:
    """Vectorised error function (Abramowitz and Stegun 7.1.26, absolute error under 1.5e-7)."""
    x = np.asarray(x, dtype=float)
    sign = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
    return sign * (1.0 - poly * np.exp(-a * a))


def norm_cdf(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + erf(np.asarray(x, dtype=float) / math.sqrt(2.0)))


def ordered(p10: np.ndarray, p50: np.ndarray, p90: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Sort crossing quantiles so the quantile function stays monotone."""
    q = np.sort(np.stack(np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (p10, p50, p90)))), axis=0)
    return q[0], q[1], q[2]


def quantile(u: np.ndarray, p10: np.ndarray, p50: np.ndarray, p90: np.ndarray) -> np.ndarray:
    """Delay at probability level u (broadcasts over legs and paths)."""
    lo, mid, hi = ordered(p10, p50, p90)
    u = np.clip(np.asarray(u, dtype=float), U_EPS, 1.0 - U_EPS)
    lo_slope = (mid - lo) / 0.4
    hi_slope = (hi - mid) / 0.4
    scale = (hi - mid) / LN5
    lower = lo - 0.5 * lo_slope * (0.1 - u)
    body_lo = lo + lo_slope * (u - 0.1)
    body_hi = mid + hi_slope * (u - 0.5)
    upper = hi + scale * np.log(0.1 / (1.0 - u))
    return np.where(u < 0.1, lower, np.where(u < 0.5, body_lo, np.where(u <= 0.9, body_hi, upper)))


def seed_from(run_id: str) -> int:
    return int.from_bytes(hashlib.sha256(run_id.encode()).digest()[:8], "little")


class PathSampler:
    """Draws (paths, legs) own-delay samples with a shared shock per group (airport-hour)."""

    def __init__(self, rho: float = 0.5, seed: int | str = 0) -> None:
        if not 0.0 <= rho <= 1.0:
            raise ValueError("rho must lie in [0, 1]")
        self.rho = rho
        self.rng = np.random.default_rng(seed_from(seed) if isinstance(seed, str) else seed)

    def uniforms(self, groups: np.ndarray, n_paths: int) -> np.ndarray:
        groups = np.asarray(groups, dtype=np.int64)
        n_groups = int(groups.max()) + 1 if groups.size else 0
        shared = self.rng.standard_normal((n_paths, n_groups))
        own = self.rng.standard_normal((n_paths, groups.size))
        latent = math.sqrt(self.rho) * shared[:, groups] + math.sqrt(1.0 - self.rho) * own
        return norm_cdf(latent)

    def sample(self, p10: np.ndarray, p50: np.ndarray, p90: np.ndarray, groups: np.ndarray,
               n_paths: int) -> np.ndarray:
        return quantile(self.uniforms(groups, n_paths), p10, p50, p90)
