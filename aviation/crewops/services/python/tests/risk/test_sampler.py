"""Tests for the quantile sampler and the airport-hour copula."""

# Author: Animesh Kumar Dubey
import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from crewops.risk import sampler as sp

finite = st.floats(min_value=-60, max_value=400, allow_nan=False, allow_infinity=False)


@given(finite, finite, finite)
@settings(max_examples=200, deadline=None)
def test_quantile_function_is_monotone_and_hits_its_knots(a, b, c):
    u = np.linspace(0, 1, 101)
    x = sp.quantile(u, a, b, c)
    assert np.all(np.diff(x) >= -1e-9)
    lo, mid, hi = sorted((a, b, c))
    assert sp.quantile(0.1, a, b, c) == pytest.approx(lo, abs=1e-6)
    assert sp.quantile(0.5, a, b, c) == pytest.approx(mid, abs=1e-6)
    assert sp.quantile(0.9, a, b, c) == pytest.approx(hi, abs=1e-6)


def test_tails_are_bounded_below_and_long_above():
    low = sp.quantile(0.0, 0.0, 10.0, 40.0)
    assert -2 < low < 0
    assert sp.quantile(0.99, 0.0, 10.0, 40.0) > 40 + 30 * math.log(10) / math.log(5) - 1
    assert sp.quantile(np.array([0.95]), 5.0, 5.0, 5.0)[0] == 5.0


def test_erf_and_cdf_are_accurate():
    xs = np.linspace(-4, 4, 81)
    assert np.max(np.abs(sp.erf(xs) - np.array([math.erf(v) for v in xs]))) < 2e-7
    assert sp.norm_cdf(np.array([0.0]))[0] == pytest.approx(0.5)


def test_sampler_reproduces_quantiles_and_correlates_groups():
    s = sp.PathSampler(rho=0.6, seed="run-1")
    p10, p50, p90 = np.array([0.0, 0.0, 0.0]), np.array([10.0, 10.0, 10.0]), np.array([40.0, 40.0, 40.0])
    x = s.sample(p10, p50, p90, np.array([0, 0, 1]), 20000)
    q = np.quantile(x[:, 0], [0.1, 0.5, 0.9])
    assert q == pytest.approx([0.0, 10.0, 40.0], abs=1.5)
    same = np.corrcoef(x[:, 0], x[:, 1])[0, 1]
    other = np.corrcoef(x[:, 0], x[:, 2])[0, 1]
    assert same > 0.4 and abs(other) < 0.05
    again = sp.PathSampler(rho=0.6, seed="run-1").sample(p10, p50, p90, np.array([0, 0, 1]), 20000)
    assert np.array_equal(x, again)
    assert sp.seed_from("a") == sp.seed_from("a") != sp.seed_from("b")
    assert sp.PathSampler(seed=3).uniforms(np.array([], dtype=int), 4).shape == (4, 0)


def test_rho_must_be_a_correlation():
    with pytest.raises(ValueError):
        sp.PathSampler(rho=1.5)
