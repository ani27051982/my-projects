# Author: Animesh Kumar Dubey
"""Qdrant-backed, tenant-filtered knowledge ingestion and retrieval.

A document changes in three steps, driven by the Java API: the new version is indexed but not yet
searched, then it is switched on, and only then the older versions are removed. Each step can be
repeated, so a failure in the middle never leaves a tenant without the document.

A long document is stored in pieces, because an agent and the embedding model read only so much
of one text. Every piece carries the document's source and version, so the steps treat them as one.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence

from qdrant_client import QdrantClient, models

from app.domain import RetrievedEvidence
from app.providers import Embedder, configured_embedding_dimension
from app.rerank import Reranker, build_reranker

PIECE_CHARS = 1_000  # About what the local embedding model reads.
OVERLAP_CHARS = 150  # So that a rule at a cut is whole in one of the two pieces.
MAX_EXCERPT_CHARS = 1_500


def split(text: str) -> list[str]:
    """Overlapping pieces, cut after a paragraph, a sentence or a word where there is one."""
    pieces = []
    start = 0
    while len(text) - start > PIECE_CHARS:
        end = start + PIECE_CHARS
        for mark in ("\n\n", "\n", ". ", " "):
            found = text.rfind(mark, start + PIECE_CHARS // 2, end)
            if found >= 0:
                end = found + len(mark)
                break
        pieces.append(text[start:end].strip())
        start = end - OVERLAP_CHARS
        word = text.find(" ", start, end)  # Start with a whole word.
        start = word + 1 if word >= 0 else start
    # A long gap gives a piece without any text, which no embedding model takes.
    return [piece for piece in (*pieces, text[start:].strip()) if piece]


class KnowledgeRetriever:
    """Stores policy/playbook chunks and enforces tenant filtering at query time."""

    def __init__(
        self,
        client: QdrantClient,
        embedder: Embedder,
        collection: str,
        vector_size: int,
        reranker: Reranker | None = None,
    ) -> None:
        self._client = client
        self._embedder = embedder
        self._collection = collection
        self._vector_size = vector_size
        self._reranker = reranker

    @classmethod
    def from_environment(cls, embedder: Embedder) -> KnowledgeRetriever:
        client = QdrantClient(url=os.getenv("QDRANT_URL", "http://localhost:6333"), timeout=5)
        collection = os.getenv("QDRANT_COLLECTION", "commerce_knowledge")
        size = configured_embedding_dimension()
        if not client.collection_exists(collection):
            client.create_collection(
                collection_name=collection,
                vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE),
            )
        for field_name in ("tenant_id", "source_id"):
            client.create_payload_index(
                collection_name=collection,
                field_name=field_name,
                field_schema=models.PayloadSchemaType.KEYWORD,
            )
        # Text indexed before documents had versions stays searchable.
        client.set_payload(
            collection_name=collection,
            payload={"active": True, "version": 0},
            points=models.Filter(
                must=[models.IsEmptyCondition(is_empty=models.PayloadField(key="active"))]
            ),
            wait=True,
        )
        return cls(client, embedder, collection, size, build_reranker())

    def ingest(
        self,
        tenant_id: str,
        source_id: str,
        title: str,
        category: str,
        text: str,
        *,
        version: int = 0,
        active: bool = True,
    ) -> str:
        """Index one version of a document and return the id of its first piece.

        With ``active=False`` searches do not see it yet. The id of a piece comes from its text, so
        indexing again changes nothing and a citation stays the same.
        """
        normalized_text = text.strip()
        if not normalized_text or len(normalized_text) > 12_000:
            raise ValueError("Document must contain 1 to 12000 characters")
        points = []
        for piece in split(normalized_text):
            chunk_id = hashlib.sha256(
                f"{tenant_id}:{source_id}:{version}:{piece}".encode()
            ).hexdigest()
            vector = self._embedder.embed(piece)
            if len(vector) != self._vector_size:
                raise ValueError("Embedding dimension does not match the Qdrant collection")
            points.append(
                models.PointStruct(
                    id=chunk_id[:32],
                    vector=vector,
                    payload={
                        "tenant_id": tenant_id,
                        "source_id": source_id,
                        "chunk_id": chunk_id,
                        "title": title[:200],
                        "category": category,
                        "text": piece,
                        "version": version,
                        "active": active,
                    },
                )
            )
        # All pieces in one request, so that none is missing when this version is switched on.
        self._client.upsert(collection_name=self._collection, wait=True, points=points)
        return points[0].payload["chunk_id"]

    def activate(self, tenant_id: str, source_id: str, version: int) -> None:
        """Search this version from now on, then remove the older ones.

        Raises LookupError when the version is not in the index.
        """
        if self.has_newer(tenant_id, source_id, version):
            self.remove(tenant_id, source_id, version)  # A late retry must not bring it back.
            return
        this_version = _versions(tenant_id, source_id, models.Range(gte=version, lte=version))
        if self._client.count(self._collection, count_filter=this_version).count == 0:
            raise LookupError("This version is not indexed")
        self._client.set_payload(
            collection_name=self._collection,
            payload={"active": True},
            points=this_version,
            wait=True,
        )
        self._delete(_versions(tenant_id, source_id, models.Range(lt=version)))

    def remove(self, tenant_id: str, source_id: str, version: int) -> None:
        """Take one version out of the index, whether it was finished or not."""
        self._delete(_versions(tenant_id, source_id, models.Range(gte=version, lte=version)))

    def has_newer(self, tenant_id: str, source_id: str, version: int) -> bool:
        """Whether a later version of the document is already in use."""
        newer = _versions(tenant_id, source_id, models.Range(gt=version))
        newer.must.append(_equals("active", True))
        return self._client.count(self._collection, count_filter=newer).count > 0

    def _delete(self, points: models.Filter) -> None:
        self._client.delete(
            collection_name=self._collection,
            points_selector=models.FilterSelector(filter=points),
            wait=True,
        )

    def retrieve(
        self, tenant_id: str, query: str, categories: Sequence[str], limit: int = 5
    ) -> list[RetrievedEvidence]:
        """Return only matching tenant/category sources; never silently broaden scope."""
        if not tenant_id.strip() or not categories:
            return []
        vector = self._embedder.embed(query)
        if len(vector) != self._vector_size:
            raise ValueError("Embedding dimension does not match the Qdrant collection")
        limit = max(1, min(limit, 10))
        result = self._client.query_points(
            collection_name=self._collection,
            query=vector,
            query_filter=models.Filter(
                must=[
                    _equals("tenant_id", tenant_id),
                    _equals("active", True),
                    models.FieldCondition(
                        key="category", match=models.MatchAny(any=list(categories))
                    ),
                ]
            ),
            # A reranker reads more candidates than it returns.
            limit=limit * 4 if self._reranker else limit,
            with_payload=True,
        )
        evidence: list[RetrievedEvidence] = []
        for point in result.points:
            payload = point.payload or {}
            # Defense in depth: reject any result that violates the filters.
            if payload.get("tenant_id") != tenant_id or not payload.get("active"):
                continue
            evidence.append(
                RetrievedEvidence(
                    chunk_id=str(payload.get("chunk_id", "")),
                    source_id=str(payload.get("source_id", "")),
                    title=str(payload.get("title", "")),
                    excerpt=str(payload.get("text", ""))[:MAX_EXCERPT_CHARS],
                    score=max(0.0, min(float(point.score or 0.0), 1.0)),
                )
            )
        if self._reranker:
            order = self._reranker.order(query, [f"{e.title}. {e.excerpt}" for e in evidence])
            evidence = [evidence[position] for position in order]
        return evidence[:limit]


def _equals(key: str, value: str | bool) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=value))


def _versions(tenant_id: str, source_id: str, versions: models.Range) -> models.Filter:
    return models.Filter(
        must=[
            _equals("tenant_id", tenant_id),
            _equals("source_id", source_id),
            models.FieldCondition(key="version", range=versions),
        ]
    )
