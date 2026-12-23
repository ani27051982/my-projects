# Author: Animesh Kumar Dubey
"""Second look at search results: put the passages that answer the question best first.

Vector search compares two summaries of meaning made separately. A reranker reads the question
and each passage together. ``RERANKER`` selects one:

* ``none`` (default): keep the order of the vector search.
* ``lexical``: BM25 word overlap within the candidates. No model, microseconds.
* ``huggingface``: a cross-encoder, by default ``cross-encoder/ms-marco-MiniLM-L6-v2`` (23M
  parameters, runs on CPU). Needs the image built with ``INSTALL_ML=true``.

``python -m app.evaluation --reranker lexical`` scores each choice on fixed questions.
"""

from __future__ import annotations

import logging
import math
import os
import re
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any, Protocol

RERANKERS = ("none", "lexical", "huggingface")
DEFAULT_CROSS_ENCODER = "cross-encoder/ms-marco-MiniLM-L6-v2"
MAX_PASSAGE_CHARS = 2_000
log = logging.getLogger("commerce.agents.rerank")


class Reranker(Protocol):
    def order(self, query: str, passages: Sequence[str]) -> list[int]:
        """Positions of the passages, best first. Every position appears once."""


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _by_score(scores: Sequence[float]) -> list[int]:
    return sorted(range(len(scores)), key=lambda position: (-scores[position], position))


class LexicalReranker:
    """BM25 with the candidates themselves as the collection."""

    def __init__(self, k1: float = 1.2, b: float = 0.75) -> None:
        self._k1 = k1
        self._b = b

    def order(self, query: str, passages: Sequence[str]) -> list[int]:
        documents = [Counter(_words(passage)) for passage in passages]
        lengths = [sum(document.values()) for document in documents]
        average = (sum(lengths) / len(lengths) if lengths else 0.0) or 1.0
        scores = [0.0] * len(documents)
        for word in set(_words(query)):
            found_in = sum(1 for document in documents if word in document)
            weight = math.log(1 + (len(documents) - found_in + 0.5) / (found_in + 0.5))
            for position, document in enumerate(documents):
                count = document[word]
                norm = self._k1 * (1 - self._b + self._b * lengths[position] / average)
                scores[position] += weight * count * (self._k1 + 1) / (count + norm)
        return _by_score(scores)


def _load_cross_encoder(model_name: str) -> Any:
    """Import sentence-transformers only when the cross-encoder is actually used."""
    from sentence_transformers import CrossEncoder

    return CrossEncoder(model_name, device="cpu")


class CrossEncoderReranker:
    """A Hugging Face cross-encoder. When it fails, the order of the vector search stays."""

    def __init__(
        self,
        model_name: str = DEFAULT_CROSS_ENCODER,
        *,
        loader: Callable[[str], Any] = _load_cross_encoder,
    ) -> None:
        self.model_name = model_name
        self._loader = loader
        self._model: Any = None
        self._lock = threading.Lock()

    def order(self, query: str, passages: Sequence[str]) -> list[int]:
        if len(passages) < 2:
            return list(range(len(passages)))
        try:
            with self._lock:
                if self._model is None:
                    self._model = self._loader(self.model_name)
            pairs = [(query[:MAX_PASSAGE_CHARS], text[:MAX_PASSAGE_CHARS]) for text in passages]
            return _by_score([float(score) for score in self._model.predict(pairs)])
        except Exception as error:  # Evidence in the second-best order is better than none.
            log.warning("Reranking skipped: %s", type(error).__name__)
            return list(range(len(passages)))


def build_reranker(name: str | None = None) -> Reranker | None:
    """The reranker called ``name``, or the one selected by RERANKER and RERANKER_MODEL."""
    name = (name or os.getenv("RERANKER", "")).strip().lower() or "none"
    if name not in RERANKERS:
        raise ValueError(f"RERANKER must be one of: {', '.join(RERANKERS)}")
    if name == "huggingface":
        return CrossEncoderReranker(
            os.getenv("RERANKER_MODEL", "").strip() or DEFAULT_CROSS_ENCODER
        )
    return LexicalReranker() if name == "lexical" else None
