# Author: Animesh Kumar Dubey
"""Knowledge in a real, in-memory Qdrant: tenant scope, versions, and the order of evidence."""

import hashlib
import re

import pytest
from qdrant_client import QdrantClient, models

import app.retrieval as retrieval
from app.evaluation import HashingEmbedder
from app.retrieval import KnowledgeRetriever

CATEGORY = ["refund_policy"]


@pytest.fixture
def knowledge(monkeypatch):
    client = QdrantClient(":memory:")
    monkeypatch.setattr(retrieval, "QdrantClient", lambda **_: client)
    monkeypatch.setenv("QDRANT_COLLECTION", "unit")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "64")
    monkeypatch.delenv("RERANKER", raising=False)
    found = KnowledgeRetriever.from_environment(HashingEmbedder(64))
    found.client = client
    return found


def texts(knowledge, tenant="tenant-a", query="refund"):
    return [item.excerpt for item in knowledge.retrieve(tenant, query, CATEGORY)]


def put(knowledge, text, version, *, active=False, tenant="tenant-a", source="policy"):
    return knowledge.ingest(
        tenant, source, "Refunds", CATEGORY[0], text, version=version, active=active
    )


def test_text_must_have_a_sensible_length(knowledge):
    for text in (" ", "x" * 12_001):
        with pytest.raises(ValueError, match="1 to 12000"):
            put(knowledge, text, 1)


def long_text(marker):
    rules = [f"Rule {number}: a parcel of kind {number} goes back by post." for number in range(70)]
    return " ".join([*rules, marker])


def test_a_long_document_is_searched_and_shown_to_its_end(knowledge):
    text = long_text("Spending freeze: nobody may grant a goodwill credit.")
    assert len(text) > 3_000
    first = put(knowledge, text, 1)
    assert put(knowledge, text, 1) == first  # Indexing again adds nothing.
    stored = knowledge.client.scroll("unit", limit=100)[0]
    pieces = [point.payload["text"] for point in stored]
    assert len(pieces) == knowledge.client.count("unit").count > 3
    assert max(map(len, pieces)) <= 1_500
    assert all(
        any(rule in piece for piece in pieces) for rule in re.findall(r"Rule .*?post\.", text)
    )
    assert first in {point.payload["chunk_id"] for point in stored}

    assert texts(knowledge) == []
    knowledge.activate("tenant-a", "policy", 1)
    found = knowledge.retrieve("tenant-a", "spending freeze goodwill credit", CATEGORY, limit=1)
    assert "Spending freeze: nobody may grant a goodwill credit." in found[0].excerpt
    assert found == knowledge.retrieve(
        "tenant-a", "spending freeze goodwill credit", CATEGORY, limit=1
    )

    put(knowledge, "Refund within two days.", 2)
    knowledge.activate("tenant-a", "policy", 2)
    assert knowledge.client.count("unit").count == 1  # Every piece of the old version is gone.
    knowledge.remove("tenant-a", "policy", 2)
    assert knowledge.client.count("unit").count == 0


@pytest.mark.parametrize(
    "text",
    [
        "".join(f"{number:05}" for number in range(2_400)),
        " ".join(f"word{number}" for number in range(1_200)),
        "\n".join(f"Line {number} of the rules." for number in range(500)),
        "x" * 999 + " y",
    ],
)
def test_pieces_overlap_and_lose_nothing(text):
    pieces = retrieval.split(text)
    assert max(map(len, pieces)) <= 1_000
    position = 0
    for piece in pieces:
        start = text.index(piece, max(position - 200, 0))
        assert start <= position  # It starts inside the piece before it.
        position = max(position, start + len(piece) + 1)
    assert position >= len(text.strip())


def test_a_long_gap_gives_no_empty_piece():
    assert retrieval.split("a" * 600 + " " * 1_200 + "b" * 600) == ["a" * 600, "b" * 600]


def test_a_short_document_keeps_the_citation_it_always_had(knowledge):
    text = "Refund within five days."
    expected = hashlib.sha256(f"tenant-a:policy:1:{text}".encode()).hexdigest()
    assert put(knowledge, text, 1) == expected


def test_vectors_must_fit_the_collection(knowledge):
    wrong = KnowledgeRetriever(knowledge.client, HashingEmbedder(8), "unit", 64)
    with pytest.raises(ValueError, match="dimension"):
        put(wrong, "text", 1)
    with pytest.raises(ValueError, match="dimension"):
        wrong.retrieve("tenant-a", "refund", CATEGORY)


def test_the_collection_is_created_once(knowledge):
    chunk = put(knowledge, "Refund within five days.", 1, active=True)
    again = KnowledgeRetriever.from_environment(HashingEmbedder(64))
    (evidence,) = again.retrieve("tenant-a", "refund", CATEGORY, limit=99)
    assert (evidence.chunk_id, evidence.source_id, evidence.title) == (chunk, "policy", "Refunds")
    assert 0 < evidence.score <= 1


def test_a_new_version_replaces_the_old_text_in_three_steps(knowledge):
    put(knowledge, "Refund within five days.", 1)
    assert texts(knowledge) == []
    knowledge.activate("tenant-a", "policy", 1)
    assert texts(knowledge) == ["Refund within five days."]

    put(knowledge, "Refund within two days.", 2)
    assert texts(knowledge) == ["Refund within five days."]
    knowledge.activate("tenant-a", "policy", 2)
    knowledge.activate("tenant-a", "policy", 2)  # Repeating a step is fine.
    assert texts(knowledge) == ["Refund within two days."]
    assert knowledge.client.count("unit").count == 1


def test_a_failed_version_is_removed_and_the_old_text_stays(knowledge):
    put(knowledge, "Refund within five days.", 1, active=True)
    put(knowledge, "Refund never.", 2)
    knowledge.remove("tenant-a", "policy", 2)
    knowledge.remove("tenant-a", "policy", 2)
    assert texts(knowledge) == ["Refund within five days."]
    with pytest.raises(LookupError):
        knowledge.activate("tenant-a", "policy", 2)


def test_a_late_retry_does_not_bring_an_old_version_back(knowledge):
    put(knowledge, "Refund within two days.", 2, active=True)
    put(knowledge, "Refund within five days.", 1)
    knowledge.activate("tenant-a", "policy", 1)
    assert texts(knowledge) == ["Refund within two days."]
    assert knowledge.has_newer("tenant-a", "policy", 1)
    assert not knowledge.has_newer("tenant-a", "policy", 2)


def test_other_tenants_and_documents_are_never_touched(knowledge):
    put(knowledge, "Refund of tenant b.", 1, active=True, tenant="tenant-b")
    put(knowledge, "Refund of cards.", 1, active=True, source="cards")
    put(knowledge, "Refund within two days.", 2)
    knowledge.activate("tenant-a", "policy", 2)
    assert sorted(texts(knowledge)) == ["Refund of cards.", "Refund within two days."]
    assert texts(knowledge, "tenant-b") == ["Refund of tenant b."]


def test_text_from_before_versions_stays_searchable_until_it_is_replaced(knowledge):
    vector = HashingEmbedder(64).embed("Refund the old way.")
    old = {
        "tenant_id": "tenant-a",
        "source_id": "policy",
        "chunk_id": "c",
        "title": "Refunds",
        "category": CATEGORY[0],
        "text": "Refund the old way.",
    }
    knowledge.client.upsert("unit", [models.PointStruct(id=1, vector=vector, payload=old)])
    assert texts(knowledge) == []
    KnowledgeRetriever.from_environment(HashingEmbedder(64))
    assert texts(knowledge) == ["Refund the old way."]
    put(knowledge, "Refund the new way.", 1)
    knowledge.activate("tenant-a", "policy", 1)
    assert texts(knowledge) == ["Refund the new way."]


def test_nothing_is_searched_without_a_tenant_or_a_category(knowledge):
    put(knowledge, "Refund within five days.", 1, active=True)
    assert knowledge.retrieve(" ", "refund", CATEGORY) == []
    assert knowledge.retrieve("tenant-a", "refund", []) == []


@pytest.mark.parametrize("payload", [None, {"tenant_id": "tenant-b"}, {"tenant_id": "tenant-a"}])
def test_a_store_that_ignores_the_filters_still_leaks_nothing(payload):
    class Careless:
        def query_points(self, **_):
            point = type("Point", (), {"payload": payload, "score": 0.9})
            return type("Result", (), {"points": [point]})

    careless = KnowledgeRetriever(Careless(), HashingEmbedder(8), "unit", 8)
    assert careless.retrieve("tenant-a", "refund", CATEGORY) == []


def test_a_reranker_sees_more_candidates_than_it_returns(knowledge, monkeypatch):
    monkeypatch.setenv("RERANKER", "lexical")
    ranked = KnowledgeRetriever.from_environment(HashingEmbedder(64))
    for number in range(12):
        put(knowledge, f"Refund rule {number} about parcels.", 1, active=True, source=f"s{number}")
    put(knowledge, "Goodwill credit needs a team lead.", 1, active=True, source="credit")
    found = ranked.retrieve("tenant-a", "who approves a goodwill credit", CATEGORY, limit=4)
    assert len(found) == 4
    assert found[0].source_id == "credit"
