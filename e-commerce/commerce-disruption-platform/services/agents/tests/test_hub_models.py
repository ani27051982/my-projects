# Author: Animesh Kumar Dubey
"""Smoke tests with real models from huggingface.co, left out by default (pyproject.toml).

    pip install -r requirements-dev.txt -r requirements-ml.txt \\
        --extra-index-url https://download.pytorch.org/whl/cpu
    pytest -m hub --no-cov

The first run downloads about 90 MB for each MiniLM model and 270 MB for the DistilBERT NLI model;
set HF_HOME to cache them between CI runs.
"""

import numpy as np
import pytest

from app.providers import HuggingFaceEmbedder
from app.rerank import CrossEncoderReranker
from app.triage import CATEGORY_LABELS, URGENCY_LABELS, ZeroShotTriage

pytestmark = pytest.mark.hub


def test_minilm_embedding_has_384_normalized_dimensions():
    embedder = HuggingFaceEmbedder()
    vector = embedder.embed("Regional carrier hub flooded; parcel pickups suspended.")
    assert len(vector) == 384
    assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-4)
    similar = embedder.embed("Carrier depot under water, pickups stopped.")
    unrelated = embedder.embed("Quarterly marketing newsletter about spring colours.")
    assert np.dot(vector, similar) > np.dot(vector, unrelated)


def test_zero_shot_triage_labels_a_flood_event():
    triage = ZeroShotTriage()
    result = triage.classify(
        "Severe flooding has shut the regional carrier hub; all parcel pickups are halted "
        "until further notice.",
        "carrier_outage",
    )
    assert result["provider"] == "huggingface"
    assert result["model"] == "typeform/distilbert-base-uncased-mnli"
    assert result["urgency"] in URGENCY_LABELS
    assert result["category"] in CATEGORY_LABELS
    assert 0 < result["urgency_score"] <= 1 and 0 < result["category_score"] <= 1


def test_the_cross_encoder_finds_the_answer():
    passages = [
        "Overtime shifts for a pick backlog need the site manager.",
        "A goodwill credit is approved by a team lead.",
        "Parcels on the road cannot be rerouted.",
    ]
    assert CrossEncoderReranker().order("Who signs off a goodwill credit?", passages)[0] == 1
