# Author: Animesh Kumar Dubey
"""Qdrant-backed, tenant-filtered knowledge ingestion and retrieval."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence

from qdrant_client import QdrantClient, models

from app.domain import RetrievedEvidence
from app.providers import Embedder, configured_embedding_dimension


class KnowledgeRetriever:
    """Stores policy/playbook chunks and enforces tenant filtering at query time."""

    def __init__(
        self, client: QdrantClient, embedder: Embedder, collection: str, vector_size: int
    ) -> None:
        self._client = client
        self._embedder = embedder
        self._collection = collection
        self._vector_size = vector_size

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
        client.create_payload_index(
            collection_name=collection,
            field_name="tenant_id",
            field_schema=models.PayloadSchemaType.KEYWORD,
        )
        return cls(client, embedder, collection, size)

    def ingest(self, tenant_id: str, source_id: str, title: str, category: str, text: str) -> str:
        """Upsert one bounded document chunk with stable source identity."""
        normalized_text = text.strip()
        if not normalized_text or len(normalized_text) > 12_000:
            raise ValueError("Document chunk must contain 1 to 12000 characters")
        chunk_id = hashlib.sha256(f"{tenant_id}:{source_id}:{normalized_text}".encode()).hexdigest()
        vector = self._embedder.embed(normalized_text)
        if len(vector) != self._vector_size:
            raise ValueError("Embedding dimension does not match the Qdrant collection")
        point_id = chunk_id[:32]
        self._client.upsert(
            collection_name=self._collection,
            wait=True,
            points=[
                models.PointStruct(
                    id=point_id,
                    vector=vector,
                    payload={
                        "tenant_id": tenant_id,
                        "source_id": source_id,
                        "chunk_id": chunk_id,
                        "title": title[:200],
                        "category": category,
                        "text": normalized_text,
                    },
                )
            ],
        )
        return chunk_id

    def retrieve(
        self, tenant_id: str, query: str, categories: Sequence[str], limit: int = 5
    ) -> list[RetrievedEvidence]:
        """Return only matching tenant/category sources; never silently broaden scope."""
        if not tenant_id.strip() or not categories:
            return []
        vector = self._embedder.embed(query)
        if len(vector) != self._vector_size:
            raise ValueError("Embedding dimension does not match the Qdrant collection")
        result = self._client.query_points(
            collection_name=self._collection,
            query=vector,
            query_filter=models.Filter(
                must=[
                    models.FieldCondition(
                        key="tenant_id", match=models.MatchValue(value=tenant_id)
                    ),
                    models.FieldCondition(
                        key="category", match=models.MatchAny(any=list(categories))
                    ),
                ]
            ),
            limit=max(1, min(limit, 10)),
            with_payload=True,
        )
        evidence: list[RetrievedEvidence] = []
        for point in result.points:
            payload = point.payload or {}
            # Defense in depth: reject any result that violates the tenant filter.
            if payload.get("tenant_id") != tenant_id:
                continue
            evidence.append(
                RetrievedEvidence(
                    chunk_id=str(payload.get("chunk_id", "")),
                    source_id=str(payload.get("source_id", "")),
                    title=str(payload.get("title", "")),
                    excerpt=str(payload.get("text", ""))[:1_500],
                    score=max(0.0, min(float(point.score or 0.0), 1.0)),
                )
            )
        return evidence
