# Author: Animesh Kumar Dubey
import numpy as np

from app.features import (
    FEATURE_DIM,
    Context,
    Route,
    encode_candidates,
    encode_context,
    encode_pair,
)
from app.rewards import FAILURE_PENALTY, reward
from app.simulator import ROUTES, CorridorSimulator, quoted_cost_bps, rules_choice


def test_feature_shapes_and_unknown_values(eur_context, eur_routes):
    x = encode_candidates(eur_context, eur_routes, {"atlas-swift": 0.5})
    assert x.shape == (3, FEATURE_DIM)
    unknown = Context("XXX-YYY", 0.0, 25, False, "NOPE", "NOPE")
    c = encode_context(unknown)
    assert c[:5].sum() == 0  # unknown corridor encodes to zeros
    pair = encode_pair(unknown, Route("r", "nobody", "NOPE", 0, 0, 0))
    assert pair.shape == (FEATURE_DIM,)


def test_health_feature_is_used(eur_context, eur_routes):
    healthy = encode_candidates(eur_context, eur_routes)
    sick = encode_candidates(eur_context, eur_routes, {"atlas-swift": 0.0})
    assert not np.array_equal(healthy[0], sick[0])
    assert np.array_equal(healthy[1], sick[1])


def test_reward_scalar_and_vector():
    assert reward(0, 0, 0) == -FAILURE_PENALTY
    assert reward(1, 0, 0) == 1.0
    vec = reward(np.array([1, 1]), np.array([100, 0]), np.array([0, 72]))
    assert np.allclose(vec, [0.5, 0.8])
    assert reward(1, 0, 1000) == reward(1, 0, 72)  # hours are capped
    assert reward(1, 1000, 0) == 0.0  # a settled payout never scores below zero


def test_rules_choice_picks_cheapest_quote(eur_context, eur_routes):
    costs = [quoted_cost_bps(eur_context, r) for r in eur_routes]
    assert rules_choice(eur_context, eur_routes) == int(np.argmin(costs))


def test_simulator_is_reproducible_and_realistic():
    a, b = CorridorSimulator(5), CorridorSimulator(5)
    for _ in range(50):
        ca, cb = a.sample_context(), b.sample_context()
        assert ca == cb
        routes = a.candidates(ca)
        assert 3 <= len(routes) <= 4
        oa, ob = a.outcome(ca, routes[0]), b.outcome(cb, routes[0])
        assert oa == ob
        if not oa.success:
            assert oa.reason_raw and oa.reward == -FAILURE_PENALTY
        else:
            assert oa.cost_bps > 0 and oa.hours > 0


def test_simulator_route_behaviour():
    sim = CorridorSimulator(1)
    small = Context("INR-USD", 200.0, 12, True, "FAMILY")
    large = Context("INR-USD", 50_000.0, 12, True, "FAMILY")
    wallet = ROUTES["orbit-wallet"]
    assert sim.success_probability(small, wallet) > sim.success_probability(large, wallet)
    weekend_night = Context("INR-GBP", 500.0, 2, False)
    rtp = ROUTES["meridian-rtp"]
    assert sim.success_probability(weekend_night, rtp) < sim.success_probability(
        Context("INR-GBP", 500.0, 12, True), rtp
    )
    degraded = CorridorSimulator(1, degraded_partner="harbor-fx")
    harbor = ROUTES["harbor-swift"]
    assert degraded.success_probability(small, harbor) < sim.success_probability(small, harbor)
    assert -FAILURE_PENALTY < sim.expected_reward(large, ROUTES["atlas-swift"]) < 1
