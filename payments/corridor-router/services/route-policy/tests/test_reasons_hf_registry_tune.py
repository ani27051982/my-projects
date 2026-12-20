# Author: Animesh Kumar Dubey
"""Hugging Face normaliser, MLflow registry and Ray Tune search."""

import os
import sys
import types

import numpy as np
import pytest

from app import registry
from app.reasons import EXAMPLES, EmbeddingNormaliser, load_hf_encoder


def _bag_of_words(texts):
    """A stand-in encoder: hashed word counts, L2-normalised."""
    out = np.zeros((len(texts), 64))
    for i, t in enumerate(texts):
        for w in t.lower().replace(",", " ").split():
            out[i, hash(w) % 64] += 1.0
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.where(norms == 0, 1, norms)


def test_embedding_normaliser():
    norm = EmbeddingNormaliser(_bag_of_words)
    closed = norm.normalise("account closed")
    assert closed.iso_code == "AC04" and closed.source == "embedding"
    assert 0 < closed.confidence <= 1 and len(norm.codes) == len(EXAMPLES)
    vague = EmbeddingNormaliser(_bag_of_words, temperature=10.0).normalise("zzz qqq")
    assert vague.needs_review


def test_embedding_falls_back_on_model_error():
    calls = {"n": 0}

    def flaky(texts):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("model crashed")
        return _bag_of_words(texts)

    result = EmbeddingNormaliser(flaky).normalise("insufficient funds")
    assert result.source == "rules" and result.iso_code == "AM04"


def test_load_hf_encoder_with_stand_in_transformers(monkeypatch):
    torch = pytest.importorskip("torch")

    class Tok:
        @classmethod
        def from_pretrained(cls, name):
            assert name == "tiny-model"
            return cls()

        def __call__(self, texts, **kwargs):
            n = len(texts)
            return {
                "input_ids": torch.ones(n, 3, dtype=torch.long),
                "attention_mask": torch.tensor([[1, 1, 0]] * n),
            }

    class Model:
        @classmethod
        def from_pretrained(cls, name):
            return cls()

        def eval(self):
            return self

        def __call__(self, input_ids, attention_mask):
            hidden = torch.arange(input_ids.shape[0] * 3 * 4, dtype=torch.float32)
            return types.SimpleNamespace(last_hidden_state=hidden.reshape(-1, 3, 4))

    fake = types.ModuleType("transformers")
    fake.AutoTokenizer, fake.AutoModel = Tok, Model
    monkeypatch.setitem(sys.modules, "transformers", fake)
    vectors = load_hf_encoder("tiny-model")(["a", "b"])
    assert vectors.shape == (2, 4) and np.allclose(np.linalg.norm(vectors, axis=1), 1.0)


def test_registry_round_trip(trained, tmp_path, monkeypatch):
    _, report, out = trained
    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    monkeypatch.chdir(tmp_path)  # artifacts land under ./mlruns
    first = registry.log_and_register(out, {**report, "promote": True}, uri)
    assert first["alias"] == "candidate" and first["model_version"] == 1
    failed = registry.log_and_register(out, {**report, "promote": False}, uri)
    assert failed["alias"] is None
    with pytest.raises(ValueError):
        registry.approve(failed["model_version"], "animesh", uri)
    assert (
        registry.main(["--tracking-uri", uri, "approve", "--version", "1", "--by", "animesh"]) == 0
    )
    got = registry.download("champion", tmp_path / "serve", uri)
    assert (got / "policy.npz").exists() and (got / "policy.onnx").exists()
    assert registry.main(["--tracking-uri", uri, "download", "--to", str(tmp_path / "s2")]) == 0
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    with pytest.raises(SystemExit):
        registry.main(["download", "--to", "x"])


def test_train_cli_registers_in_mlflow(tmp_path, monkeypatch):
    from app.train import main

    monkeypatch.chdir(tmp_path)
    uri = f"sqlite:///{tmp_path / 'cli.db'}"
    code = main(
        ["--rows", "600", "--epochs", "1", "--seed", "4", "--out", "m", "--mlflow-uri", uri]
    )
    assert code in (0, 1) and (tmp_path / "m" / "fx_forecaster.joblib").exists()


@pytest.mark.skipif(os.getenv("SKIP_RAY_TESTS") == "1", reason="Ray test skipped on request")
def test_ray_tune_search(tmp_path):
    from ray import tune

    from app.tune import search

    result = search(
        rows=600,
        samples=2,
        seed=4,
        cpus=2,
        space={
            "lr": tune.choice([3e-3]),
            "hidden": tune.choice([16]),
            "embed": tune.choice([8]),
            "prior_precision": tune.choice([1.0]),
            "epochs": tune.choice([1, 2]),
        },
        storage=tmp_path / "ray",
    )
    assert result["trials"] == 2 and "dr_low" not in result["best_config"]
    assert result["best_config"]["hidden"] == 16 and isinstance(result["best_dr_low"], float)
