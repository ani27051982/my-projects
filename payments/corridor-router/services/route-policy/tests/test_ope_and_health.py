# Author: Animesh Kumar Dubey
import numpy as np

from app.health import HealthConfig, HealthMonitor
from app.ope import LoggedBatch, bootstrap_ci, doubly_robust, evaluate, ips, promote, snips


def _batch(target):
    return LoggedBatch(
        target_probs=np.array(target, dtype=float),
        logged_action=np.array([0, 1, 0, 1]),
        logged_prob=np.array([0.5, 0.5, 0.5, 0.5]),
        reward=np.array([1.0, 0.0, 1.0, 0.0]),
        q_hat=np.array([[0.8, 0.1]] * 4),
    )


def test_estimators_on_a_known_case():
    always_first = _batch([[1, 0]] * 4)
    assert ips(always_first) == 1.0  # (2 * 1 * 2) / 4
    assert snips(always_first) == 1.0
    # direct 0.8 + correction on the two rows that took route 0: 2 * (1 - 0.8)
    assert np.isclose(doubly_robust(always_first), 0.8 + (2 * 0.2 * 2) / 4)
    never = _batch([[0, 0]] * 4)
    assert snips(never) == 0.0


def test_bootstrap_and_promotion():
    values = np.random.default_rng(0).normal(1.0, 0.1, 500)
    lo, hi = bootstrap_ci(values, n_boot=200)
    assert lo < 1.0 < hi
    est = evaluate(_batch([[1, 0]] * 4), n_boot=100)
    assert est.dr_low <= est.dr <= est.dr_high
    assert set(est.as_dict()) == {"ips", "snips", "dr", "dr_low", "dr_high"}
    assert promote(est, live_value=est.dr_low - 0.01)
    assert not promote(est, live_value=est.dr_high)


def test_health_detects_degradation_then_down():
    mon = HealthMonitor(HealthConfig(min_observations=5, threshold=2.0))
    for _ in range(10):
        mon.record("r1", True, 100)
    assert mon.get("r1").state == "ok"
    states = [mon.record("r1", False, 900).state for _ in range(6)]
    assert "degraded" in states
    for _ in range(20):
        mon.record("r1", False, 900)
    assert mon.get("r1").state == "down" and mon.get("r1").score() == 0.0
    snap = mon.snapshot()
    assert snap[0]["route_id"] == "r1" and snap[0]["observations"] == 36
    mon.reset("r1")
    assert mon.get("r1").observations == 0 and mon.get("r1").score() == 1.0


def test_health_waits_for_enough_observations():
    mon = HealthMonitor()
    for _ in range(5):
        mon.record("r2", False, 10)
    assert mon.get("r2").state == "ok"
