# Author: Animesh Kumar Dubey
"""One reward definition shared by the simulator, training and evaluation.

A payout that settles earns 1, minus what it cost the customer (fees and FX
spread in basis points) and how long it took, but never less than 0: money
that arrives is always better than money that does not. A failed payout costs
a fixed penalty because it delays the money and needs a retry.
"""

from __future__ import annotations

import numpy as np

COST_WEIGHT = 0.5  # reward lost per 100 bps of total cost
TIME_WEIGHT = 0.2  # reward lost for a payout that takes the full 72 hours
FAILURE_PENALTY = 0.3
MAX_HOURS = 72.0


def reward(success, cost_bps, hours):
    """Vectorised reward; works on scalars or NumPy arrays."""
    success = np.asarray(success, dtype=np.float64)
    cost = COST_WEIGHT * np.asarray(cost_bps, dtype=np.float64) / 100.0
    time = TIME_WEIGHT * np.minimum(np.asarray(hours, dtype=np.float64), MAX_HOURS) / MAX_HOURS
    value = success * np.maximum(1.0 - cost - time, 0.0) - FAILURE_PENALTY * (1.0 - success)
    return value if value.ndim else float(value)
