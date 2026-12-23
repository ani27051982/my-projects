"""Forecast scores: pinball loss, p50 error and p10-p90 coverage, overall and per horizon."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import numpy as np

from crewops.forecaster.model import QUANTILES


def quantile_metrics(pred: np.ndarray, y: np.ndarray) -> dict[str, float]:
    ok = np.isfinite(y)
    pred, y = np.asarray(pred, dtype=float)[ok], np.asarray(y, dtype=float)[ok]
    if len(y) == 0:
        return {"n": 0}
    out: dict[str, float] = {"n": int(len(y))}
    losses = []
    for i, q in enumerate(QUANTILES):
        diff = y - pred[:, i]
        loss = float(np.mean(np.maximum(q * diff, (q - 1) * diff)))
        out[f"pinball_p{int(q * 100)}"] = loss
        losses.append(loss)
    out["pinball"] = float(np.mean(losses))
    out["mae_p50"] = float(np.mean(np.abs(y - pred[:, 1])))
    out["coverage_80"] = float(np.mean((y >= pred[:, 0]) & (y <= pred[:, 2])))
    out["width_80"] = float(np.mean(pred[:, 2] - pred[:, 0]))
    return out


def report(pred: np.ndarray, y: np.ndarray, horizons: np.ndarray) -> dict:
    """{"overall": metrics, "by_horizon": {"120": metrics, ...}}"""
    horizons = np.asarray(horizons)
    return {
        "overall": quantile_metrics(pred, y),
        "by_horizon": {
            str(int(h)): quantile_metrics(pred[horizons == h], y[horizons == h]) for h in np.unique(horizons)
        },
    }


def pinball_rows(pred: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Per-row pinball loss, averaged over the three quantiles."""
    q = np.asarray(QUANTILES)[None, :]
    diff = np.asarray(y, dtype=float)[:, None] - np.asarray(pred, dtype=float)
    return np.maximum(q * diff, (q - 1) * diff).mean(axis=1)


def paired_bootstrap(
    loss_a: np.ndarray, loss_b: np.ndarray, groups: np.ndarray, n_boot: int = 2000, seed: int = 0
) -> dict[str, float]:
    """Mean of loss_a - loss_b with a 95% interval from resampling whole groups (service days) with replacement.

    Legs on the same day share weather and congestion, so days, not legs, are the independent units.
    """
    ok = np.isfinite(loss_a) & np.isfinite(loss_b)
    diff = (loss_a - loss_b)[ok]
    codes, inverse = np.unique(np.asarray(groups)[ok].astype(str), return_inverse=True)
    sums = np.bincount(inverse, weights=diff, minlength=len(codes))
    counts = np.bincount(inverse, minlength=len(codes)).astype(float)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(codes), size=(n_boot, len(codes)))
    boot = sums[picks].sum(axis=1) / counts[picks].sum(axis=1)
    return {
        "mean_diff": float(diff.mean()),
        "ci_low": float(np.quantile(boot, 0.025)),
        "ci_high": float(np.quantile(boot, 0.975)),
        "share_a_better": float(np.mean(boot < 0)),
        "groups": int(len(codes)),
    }
