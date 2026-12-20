# Author: Animesh Kumar Dubey
"""Runs the real Hugging Face model. Needs network access to huggingface.co.

CI runs it in its own step with HF_MODEL_TESTS=1; it is skipped otherwise.
"""

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("HF_MODEL_TESTS") != "1", reason="set HF_MODEL_TESTS=1 to download the model"
)


def test_minilm_maps_rejections_to_iso_codes():
    from app.reasons import EmbeddingNormaliser, load_hf_encoder

    norm = EmbeddingNormaliser(load_hf_encoder("sentence-transformers/all-MiniLM-L6-v2"))
    cases = {
        "Beneficiary account closed": "AC04",
        "TIMEOUT waiting for correspondent ack": "TM01",
        "IBAN invalid - check digits": "AC01",
        "Insufficient balance on settlement account": "AM04",
    }
    for text, code in cases.items():
        assert norm.normalise(text).iso_code == code, text
