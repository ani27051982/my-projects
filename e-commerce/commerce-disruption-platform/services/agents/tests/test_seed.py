# Author: Animesh Kumar Dubey
"""Sample knowledge seeding: the bundled playbooks and best-effort ingestion."""

from __future__ import annotations

import json
import logging

from app.graph import SPECIALISTS
from app.seed import SAMPLE_PLAYBOOKS, seed_sample_knowledge


class RecordingRetriever:
    def __init__(self, fail_on: set[str] | None = None) -> None:
        self.fail_on = fail_on or set()
        self.ingested: list[tuple[str, str, str, str, str]] = []
        self.replaced = None

    def has_newer(self, tenant_id, source_id, version):
        return source_id == self.replaced

    def ingest(self, tenant_id, source_id, title, category, text):
        if source_id in self.fail_on:
            raise ValueError("embedding dimension mismatch")
        self.ingested.append((tenant_id, source_id, title, category, text))
        return f"chunk-{source_id}"


def test_bundled_playbooks_cover_every_specialist_category():
    documents = json.loads(SAMPLE_PLAYBOOKS.read_text(encoding="utf-8"))
    categories = {category for spec in SPECIALISTS.values() for category in spec["categories"]}
    assert {item["category"] for item in documents} == categories
    assert len({item["source_id"] for item in documents}) == len(documents) == 9
    for item in documents:
        assert set(item) == {"source_id", "title", "category", "text"}
        assert "synthetic" in item["title"].lower()
        assert 0 < len(item["text"]) <= 12_000


def test_seed_ingests_every_playbook_for_the_tenant():
    retriever = RecordingRetriever()
    assert seed_sample_knowledge(retriever, "demo-retail") == 9
    assert {entry[0] for entry in retriever.ingested} == {"demo-retail"}


def test_failing_documents_are_logged_and_skipped(caplog):
    retriever = RecordingRetriever(fail_on={"sample-refund-policy-001"})
    with caplog.at_level(logging.WARNING, logger="commerce.agents.seed"):
        assert seed_sample_knowledge(retriever, "demo-retail") == 8
    assert "sample-refund-policy-001" in caplog.text
    assert "ValueError" in caplog.text
    assert "dimension" not in caplog.text


def test_malformed_documents_are_skipped(tmp_path, caplog):
    path = tmp_path / "docs.json"
    good = {"source_id": "s1", "title": "T", "category": "refund_policy", "text": "Body"}
    path.write_text(json.dumps([good, {"source_id": "s2"}, "not-a-document"]), encoding="utf-8")
    retriever = RecordingRetriever()
    with caplog.at_level(logging.WARNING, logger="commerce.agents.seed"):
        assert seed_sample_knowledge(retriever, "tenant-a", path) == 1
    assert "s2" in caplog.text
    assert "unknown" in caplog.text


def test_unreadable_or_wrongly_shaped_files_index_nothing(tmp_path):
    retriever = RecordingRetriever()
    assert seed_sample_knowledge(retriever, "tenant-a", tmp_path / "missing.json") == 0
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert seed_sample_knowledge(retriever, "tenant-a", broken) == 0
    shaped = tmp_path / "object.json"
    shaped.write_text('{"source_id": "x"}', encoding="utf-8")
    assert seed_sample_knowledge(retriever, "tenant-a", shaped) == 0
    assert retriever.ingested == []


def test_a_restart_does_not_bring_back_a_replaced_sample():
    retriever = RecordingRetriever()
    retriever.replaced = "sample-inventory-policy-001"
    assert seed_sample_knowledge(retriever, "demo-retail") == 8
    assert "sample-inventory-policy-001" not in {entry[1] for entry in retriever.ingested}
