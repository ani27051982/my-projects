# Author: Animesh Kumar Dubey
"""Qdrant adapter tests verify tenant scope and document validation."""

import pytest

from app.retrieval import KnowledgeRetriever


class FakeEmbedder:
    def __init__(self, vector=None):
        self.vector = vector or [0.1, 0.2, 0.3]
        self.inputs = []

    def embed(self, text):
        self.inputs.append(text)
        return self.vector


class FakeQdrant:
    def __init__(self, *, wrong_tenant=False):
        self.wrong_tenant = wrong_tenant
        self.last_filter = None
        self.last_point = None

    def upsert(self, **kwargs):
        self.last_point = kwargs["points"][0]

    def query_points(self, **kwargs):
        self.last_filter = kwargs["query_filter"]
        tenant = "other-tenant" if self.wrong_tenant else "tenant-a"
        return type(
            "Result",
            (),
            {
                "points": [
                    type(
                        "Point",
                        (),
                        {
                            "payload": {
                                "tenant_id": tenant,
                                "source_id": "policy-1",
                                "chunk_id": "chunk-1",
                                "title": "Policy",
                                "text": "Use alternate stock only after checking capacity.",
                            },
                            "score": 0.82,
                        },
                    )()
                ]
            },
        )()


def test_ingest_rejects_empty_and_overlong_chunks():
    retriever = KnowledgeRetriever(FakeQdrant(), FakeEmbedder(), "knowledge", 3)
    with pytest.raises(ValueError, match="1 to 12000"):
        retriever.ingest("tenant-a", "source-1", "Playbook", "fulfillment", " ")
    with pytest.raises(ValueError, match="1 to 12000"):
        retriever.ingest("tenant-a", "source-1", "Playbook", "fulfillment", "x" * 12_001)


def test_ingest_rejects_vector_dimension_mismatch():
    retriever = KnowledgeRetriever(FakeQdrant(), FakeEmbedder([0.1]), "knowledge", 3)
    with pytest.raises(ValueError, match="dimension"):
        retriever.ingest("tenant-a", "source-1", "Playbook", "fulfillment", "text")


def test_ingest_stores_tenant_and_source_metadata():
    client = FakeQdrant()
    retriever = KnowledgeRetriever(client, FakeEmbedder(), "knowledge", 3)
    chunk_id = retriever.ingest("tenant-a", "source-1", "Playbook", "fulfillment", "source text")
    assert client.last_point.payload["tenant_id"] == "tenant-a"
    assert client.last_point.payload["source_id"] == "source-1"
    assert client.last_point.payload["chunk_id"] == chunk_id


def test_retrieve_applies_tenant_filter_and_returns_evidence():
    client = FakeQdrant()
    retriever = KnowledgeRetriever(client, FakeEmbedder(), "knowledge", 3)
    evidence = retriever.retrieve("tenant-a", "carrier delay", ["fulfillment"], limit=99)
    assert len(evidence) == 1
    assert evidence[0].chunk_id == "chunk-1"
    assert evidence[0].score == 0.82
    assert client.last_filter.must[0].key == "tenant_id"
    assert client.last_filter.must[0].match.value == "tenant-a"


def test_retrieve_discards_cross_tenant_result_even_if_store_ignores_filter():
    retriever = KnowledgeRetriever(FakeQdrant(wrong_tenant=True), FakeEmbedder(), "knowledge", 3)
    assert retriever.retrieve("tenant-a", "carrier delay", ["fulfillment"]) == []


def test_retrieve_returns_empty_for_missing_tenant_or_categories():
    retriever = KnowledgeRetriever(FakeQdrant(), FakeEmbedder(), "knowledge", 3)
    assert retriever.retrieve(" ", "query", ["fulfillment"]) == []
    assert retriever.retrieve("tenant-a", "query", []) == []
