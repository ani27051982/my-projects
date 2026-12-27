# Author: Animesh Kumar Dubey
"""The model files in models/, as they go into the image."""

import json
from pathlib import Path

import numpy as np
import pytest

from app.features import encode_candidates
from app.policy import NeuralLinearPolicy
from app.simulator import ROUTES, CorridorSimulator

MODELS = Path(__file__).parents[1] / "models"


@pytest.fixture(scope="module")
def shipped():
    return NeuralLinearPolicy.load(MODELS / "policy.npz")


@pytest.mark.parametrize("route_id", ROUTES)
def test_a_partner_that_gets_worse_gets_fewer_payouts(shipped, route_id):
    sim = CorridorSimulator(seed=5)
    contexts = [sim.sample_context() for _ in range(600)]
    levels = (1.0, 0.9, 0.8, 0.7, 0.6, 0.5)
    share = dict.fromkeys(levels, 0.0)
    for ctx in contexts:
        routes = sim.candidates(ctx)
        ids = [r.route_id for r in routes]
        if route_id not in ids:
            continue
        for level in levels:
            x = encode_candidates(ctx, routes, {route_id: level})
            chances = shipped.choice_probabilities(x, np.random.default_rng(1))
            share[level] += chances[ids.index(route_id)]
    assert share[0.6] < share[1.0], share
    assert share[0.5] < share[0.7] < share[0.9], share


def test_the_report_belongs_to_the_shipped_model(shipped):
    report = json.loads((MODELS / "report.json").read_text())
    assert report["version"] == shipped.version and report["promote"] is True
