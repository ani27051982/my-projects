# Author: Animesh Kumar Dubey
"""Rerankers return every passage once, the best first, and never fail a search."""

import sys
import types

import pytest

import app.rerank as rerank
from app.rerank import CrossEncoderReranker, LexicalReranker, build_reranker

PASSAGES = ["Overtime needs the site manager.", "Refunds take five days.", "Parcels are rerouted."]


def test_word_overlap_decides():
    assert LexicalReranker().order("How many days do refunds take?", PASSAGES)[0] == 1
    assert LexicalReranker().order("nothing in common", PASSAGES) == [0, 1, 2]
    assert LexicalReranker().order("anything", []) == []
    assert LexicalReranker().order("anything", ["", ""]) == [0, 1]


def test_rare_words_weigh_more_than_common_ones():
    passages = ["the the the the order", "the backlog", "the parcel"]
    assert LexicalReranker().order("the backlog", passages)[0] == 1


def test_cross_encoder_scores_pairs_and_is_loaded_once():
    loads = []

    class Model:
        def predict(self, pairs):
            assert all(question == "q" * 2_000 for question, _ in pairs)
            return [0.1, 0.9, 0.5]

    reranker = CrossEncoderReranker("tiny", loader=lambda name: loads.append(name) or Model())
    assert reranker.order("q" * 9_000, PASSAGES) == [1, 2, 0]
    reranker.order("q" * 9_000, PASSAGES)
    assert loads == ["tiny"]
    assert reranker.order("q", PASSAGES[:1]) == [0]


def test_a_broken_model_keeps_the_order_of_the_search(caplog):
    def broken(_):
        raise OSError("no such model")

    assert CrossEncoderReranker(loader=broken).order("q", PASSAGES) == [0, 1, 2]
    assert "Reranking skipped: OSError" in caplog.text


def test_selection_by_environment(monkeypatch):
    monkeypatch.delenv("RERANKER", raising=False)
    monkeypatch.delenv("RERANKER_MODEL", raising=False)
    assert build_reranker() is None
    assert isinstance(build_reranker("lexical"), LexicalReranker)
    monkeypatch.setenv("RERANKER", " HuggingFace ")
    assert build_reranker().model_name == rerank.DEFAULT_CROSS_ENCODER
    monkeypatch.setenv("RERANKER", "best")
    with pytest.raises(ValueError, match="must be one of"):
        build_reranker()


def test_the_library_is_imported_only_when_needed(monkeypatch):
    module = types.ModuleType("sentence_transformers")
    module.CrossEncoder = lambda name, device: (name, device)
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    assert rerank._load_cross_encoder("tiny") == ("tiny", "cpu")
