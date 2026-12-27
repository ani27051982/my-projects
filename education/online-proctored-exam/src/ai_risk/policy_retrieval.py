"""Find policy passages for reviewers, with their source. Author: Animesh Kumar Dubey.

Two searches run side by side: BM25 for the exact words and Qdrant vectors for similar wording.
Their rankings are merged with reciprocal rank fusion. A tenant sees its own policies and the
shared ones, never another tenant's. Passages that are not clearly about the question are left
out, so an empty answer is possible and means that the policies say nothing about it.

The default embedder hashes words and word parts. It needs no download and copes with word forms
and typing errors, but it does not know synonyms. Set EMBEDDING_MODEL to use a
sentence-transformers model instead (`vector` extra). If it can't be loaded, the default is used
and the log says so. That path has not been run with a real model here, because the model host
could not be reached.
"""

import logging
import math
import re
import time
import uuid
import zlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
from qdrant_client import QdrantClient, models

logger = logging.getLogger(__name__)

SHARED_TENANT = "*"
MAX_CHUNK_CHARACTERS = 1200
CANDIDATES = 20
RRF_K = 60
MIN_COVERAGE = 0.45
"""Share of the question's words, weighted by how rare they are, that a passage must contain."""
RETRY_INDEX_SECONDS = 60.0
CHUNK_NAMESPACE = uuid.UUID("2b1c2f51-8a57-5b0e-9d0c-0f3f0a9a7c11")

STOPWORDS = frozenset(
    "a about after all also am an and any are as at be because been before being but by can could "
    "did do does doing during each for from get gets got had has have having he her him his how i "
    "if in into is it its just may me might more most much must my no not of off on one only or "
    "our out over own she should so some such than that the their them then there these they this "
    "those through to too under until up us was we were what when where which while who whom why "
    "will with would you your".split()
)


@dataclass(frozen=True)
class Chunk:
    tenant_id: str
    document_id: str
    title: str
    section: str
    text: str
    number: int = 0  # place in the document

    @property
    def point_id(self) -> str:
        key = f"{self.tenant_id}/{self.document_id}/{self.section}/{self.number}"
        return str(uuid.uuid5(CHUNK_NAMESPACE, key))

    @property
    def searchable(self) -> str:
        return f"{self.title}. {self.section}. {self.text}"


@dataclass(frozen=True)
class Passage:
    document_id: str
    title: str
    section: str
    excerpt: str
    score: float  # 1 means first in both searches


def parse_policy(markdown: str) -> list[Chunk]:
    """Read one policy file: `key: value` lines between --- marks, then ## sections."""
    parts = markdown.split("---\n", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError("a policy file must start with a --- header")
    header = dict(line.split(":", 1) for line in parts[1].splitlines() if ":" in line)
    fields = {key.strip(): value.strip().strip('"') for key, value in header.items()}
    if not fields.get("id") or not fields.get("title") or not fields.get("tenant_id"):
        raise ValueError("a policy needs an id, a title and a tenant_id")
    tenant_id, document_id, title = fields["tenant_id"], fields["id"], fields["title"]
    chunks: list[Chunk] = []
    for section in re.split(r"^## +", parts[2], flags=re.MULTILINE)[1:]:
        heading, _, body = section.partition("\n")
        for text in _split(body):
            number = len(chunks)
            chunks.append(Chunk(tenant_id, document_id, title, heading.strip(), text, number))
    return chunks


def _split(body: str) -> list[str]:
    """Join paragraphs into pieces of up to MAX_CHUNK_CHARACTERS."""
    pieces: list[str] = []
    for paragraph in filter(None, (" ".join(p.split()) for p in body.split("\n\n"))):
        if pieces and len(pieces[-1]) + len(paragraph) < MAX_CHUNK_CHARACTERS:
            pieces[-1] += " " + paragraph
        else:
            pieces.append(paragraph)
    return pieces


def load_policies(directory: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("**/*.md")):
        try:
            chunks.extend(parse_policy(path.read_text(encoding="utf-8")))
        except ValueError as error:
            raise ValueError(f"{path.name}: {error}") from error
    return chunks


def words(text: str) -> list[str]:
    """Lower-case words without filler words, cut back to a rough stem."""
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]


def _stem(word: str) -> str:
    for ending, replacement in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(ending) and len(word) - len(ending) >= 3 and not word.endswith("ss"):
            word = word[: -len(ending)] + replacement
            break
    if len(word) > 3 and word[-1] == word[-2]:  # stopped -> stop
        word = word[:-1]
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


class Embedder(Protocol):
    name: str
    dimension: int
    min_similarity: float  # a passage this close counts as relevant without shared words

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Words, word pairs and word parts, hashed into a fixed number of columns."""

    name = "hashing-v1"
    dimension = 1024
    min_similarity = 0.25

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def _embed(self, text: str) -> list[float]:
        tokens = words(text)
        counts: Counter[str] = Counter(tokens)
        counts.update(" ".join(pair) for pair in zip(tokens, tokens[1:], strict=False))
        for token in tokens:
            padded = f"<{token}>"
            counts.update(f"#{padded[i : i + 4]}" for i in range(len(padded) - 3))
        vector = np.zeros(self.dimension)
        for feature, count in counts.items():
            digest = zlib.crc32(feature.encode())
            weight = 0.4 if feature[0] == "#" else 1.0
            vector[digest % self.dimension] += (1 if digest >> 31 else -1) * weight * count**0.5
        length = np.linalg.norm(vector)
        return (vector / length if length else vector).tolist()


class SentenceTransformerEmbedder:
    """A sentence-transformers model. Needs the `vector` extra and the model files."""

    min_similarity = 0.35

    def __init__(self, model_name: str) -> None:
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name)
        self.name = re.sub(r"[^a-z0-9]+", "-", model_name.lower())
        self.dimension = int(self.model.get_sentence_embedding_dimension())

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self.model.encode(list(texts), normalize_embeddings=True).tolist()


class PolicyLibrary:
    """Search over a fixed set of chunks. It informs a reviewer and never decides a case."""

    def __init__(self, chunks: Sequence[Chunk], embedder: Embedder, client: QdrantClient) -> None:
        self.chunks = {chunk.point_id: chunk for chunk in chunks}
        self.embedder = embedder
        self.client = client
        self.collection = f"exam-policies-{embedder.name}"
        self._terms = {key: Counter(words(c.searchable)) for key, c in self.chunks.items()}
        self._indexed = False
        self._next_try = 0.0

    def index(self) -> bool:
        """Put the chunks into Qdrant and drop outdated ones. Returns False if it is down."""
        self._next_try = time.monotonic() + RETRY_INDEX_SECONDS
        chunks = list(self.chunks.values())
        try:
            if not self.client.collection_exists(self.collection):
                self.client.create_collection(
                    self.collection,
                    vectors_config=models.VectorParams(
                        size=self.embedder.dimension, distance=models.Distance.COSINE
                    ),
                )
            self.client.upsert(
                self.collection,
                points=[
                    models.PointStruct(
                        id=chunk.point_id, vector=vector, payload={"tenant_id": chunk.tenant_id}
                    )
                    for chunk, vector in zip(
                        chunks, self.embedder.embed([c.searchable for c in chunks]), strict=True
                    )
                ],
            )
            outdated = models.Filter(must_not=[models.HasIdCondition(has_id=list(self.chunks))])
            self.client.delete(
                self.collection, points_selector=models.FilterSelector(filter=outdated)
            )
        except Exception as error:  # noqa: BLE001 - word search still works without Qdrant
            logger.warning("vector search is off for now: %s", type(error).__name__)
            self._indexed = False
        else:
            self._indexed = True
        return self._indexed

    def search(self, tenant_id: str, question: str, limit: int = 5) -> list[Passage]:
        if not tenant_id.strip() or tenant_id == SHARED_TENANT:
            raise ValueError("a tenant is required")
        if not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        terms = set(words(question))
        if not terms:
            return []
        visible = {
            key for key, c in self.chunks.items() if c.tenant_id in (tenant_id, SHARED_TENANT)
        }
        by_words, coverage = self._word_search(visible, terms)
        by_vector = self._vector_search(tenant_id, question)
        relevant = {key for key in by_words if coverage[key] >= MIN_COVERAGE}
        relevant |= {key for key, score in by_vector if score >= self.embedder.min_similarity}
        fused: Counter[str] = Counter()
        for ranking in (by_words[:CANDIDATES], [key for key, _ in by_vector]):
            for rank, key in enumerate(ranking, start=1):
                fused[key] += 1 / (RRF_K + rank)
        best = 2 / (RRF_K + 1)
        found = [
            (key, score / best) for key, score in fused.most_common() if key in relevant & visible
        ]
        return [
            Passage(c.document_id, c.title, c.section, c.text, round(score, 4))
            for c, score in ((self.chunks[key], score) for key, score in found[:limit])
        ]

    def _word_search(
        self, visible: set[str], terms: set[str], k1: float = 1.2, b: float = 0.75
    ) -> tuple[list[str], dict[str, float]]:
        """BM25 over what this tenant may see, plus how much of the question each chunk covers."""
        lengths = {key: self._terms[key].total() for key in visible}
        average = sum(lengths.values()) / max(len(lengths), 1)
        rarity = {}
        for term in terms:
            containing = sum(term in self._terms[key] for key in visible)
            rarity[term] = math.log(1 + (len(visible) - containing + 0.5) / (containing + 0.5))
        scores, coverage = {}, {}
        for key in visible:
            counts = self._terms[key]
            norm = k1 * (1 - b + b * lengths[key] / average)
            score = sum(
                rarity[t] * counts[t] * (k1 + 1) / (counts[t] + norm) for t in terms if t in counts
            )
            if score > 0:
                scores[key] = score
                coverage[key] = sum(rarity[t] for t in terms if t in counts) / sum(rarity.values())
        return sorted(scores, key=lambda key: (-scores[key], key)), coverage

    def _vector_search(self, tenant_id: str, question: str) -> list[tuple[str, float]]:
        if not self._indexed and (time.monotonic() < self._next_try or not self.index()):
            return []
        try:
            points = self.client.query_points(
                self.collection,
                query=self.embedder.embed([question])[0],
                query_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="tenant_id", match=models.MatchAny(any=[tenant_id, SHARED_TENANT])
                        )
                    ]
                ),
                limit=CANDIDATES,
            ).points
        except Exception as error:  # noqa: BLE001 - word search still works without Qdrant
            logger.warning("vector search failed: %s", type(error).__name__)
            self._indexed = False
            return []
        return [(str(point.id), point.score) for point in points]


def choose_embedder(model_name: str | None) -> Embedder:
    """Scoring runs in the same process, so a model that can't be loaded must not stop it."""
    if model_name:
        try:
            return SentenceTransformerEmbedder(model_name)
        except Exception as error:  # noqa: BLE001 - no package, no files, or not a model
            logger.warning(
                "EMBEDDING_MODEL %s can't be loaded, using the default search: %s",
                model_name,
                type(error).__name__,
            )
    return HashingEmbedder()


def build_library(
    directory: Path, qdrant_url: str | None = None, embedding_model: str | None = None
) -> PolicyLibrary:
    client = QdrantClient(url=qdrant_url, timeout=5) if qdrant_url else QdrantClient(":memory:")
    library = PolicyLibrary(load_policies(directory), choose_embedder(embedding_model), client)
    library.index()
    return library
