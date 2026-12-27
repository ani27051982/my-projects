# Author: Animesh Kumar Dubey
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from qdrant_client import QdrantClient

from ai_risk import policy_retrieval
from ai_risk.policy_retrieval import (
    Chunk,
    HashingEmbedder,
    PolicyLibrary,
    SentenceTransformerEmbedder,
    build_library,
    load_policies,
    parse_policy,
    words,
)
from tests.conftest import ROOT

pytestmark = pytest.mark.unit
QUESTIONS = json.loads((ROOT / "tests/data/policy_questions.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def library() -> PolicyLibrary:
    return build_library(ROOT / "policies")


def sections(library, question, limit=5):
    found = library.search("tenant-1", question, limit)
    return [f"{passage.document_id}/{passage.section}" for passage in found]


def test_the_six_shared_policies_are_loaded(library):
    assert {chunk.document_id for chunk in library.chunks.values()} == {
        "accommodations",
        "appeals",
        "evidence-standard",
        "exam-conduct",
        "privacy-and-retention",
        "technical-problems",
    }
    assert {chunk.tenant_id for chunk in library.chunks.values()} == {"*"}


def test_golden_questions_reach_recall_and_mrr(library):
    questions = QUESTIONS["questions"]
    known = {f"{c.document_id}/{c.section}" for c in library.chunks.values()}
    assert len(questions) >= 25
    hits, reciprocal = 0, 0.0
    for item in questions:
        assert set(item["answers"]) <= known, item["q"]
        found = sections(library, item["q"], limit=10)
        rank = next((i for i, s in enumerate(found, 1) if s in item["answers"]), None)
        hits += rank is not None and rank <= 3
        reciprocal += 1 / rank if rank else 0
    assert hits / len(questions) >= 0.95
    assert reciprocal / len(questions) >= 0.9


@pytest.mark.parametrize("question", QUESTIONS["nothing_relevant"])
def test_unrelated_questions_find_nothing(library, question):
    assert library.search("tenant-1", question) == []


@pytest.mark.parametrize("item", QUESTIONS["other_words"], ids=lambda item: item["q"])
def test_unknown_synonyms_give_the_right_passage_or_nothing(library, item):
    """The default embedder does not know synonyms. It must stay silent, not mislead."""
    found = sections(library, item["q"], limit=1)
    assert not found or found[0] in item["answers"]


def test_passages_carry_their_source(library):
    best = library.search("tenant-1", "Who decides an appeal?", limit=2)
    assert [passage.document_id for passage in best] == ["appeals", "appeals"]
    assert best[0].title == "Appeals"
    assert best[0].excerpt
    assert 1 >= best[0].score >= best[1].score > 0


def chunk(tenant, text, document="doc"):
    return Chunk(tenant, document, "House rules", "Calculators", text)


@pytest.mark.regression
def test_a_tenant_never_sees_the_policies_of_another():
    library = PolicyLibrary(
        [
            chunk("tenant-1", "Pocket calculators are allowed in physics exams."),
            chunk("tenant-2", "Pocket calculators are forbidden in physics exams."),
            chunk("*", "Ask about calculators before the exam."),
        ],
        HashingEmbedder(),
        QdrantClient(":memory:"),
    )
    library.index()
    question = "are calculators allowed in physics"
    one = {p.excerpt for p in library.search("tenant-1", question)}
    two = {p.excerpt for p in library.search("tenant-2", question)}
    assert "Pocket calculators are allowed in physics exams." in one
    assert not any("forbidden" in text for text in one)
    assert not any("allowed" in text for text in two)
    with pytest.raises(ValueError, match="tenant"):
        library.search("*", question)
    with pytest.raises(ValueError, match="tenant"):
        library.search(" ", question)


def test_limits_and_empty_questions(library):
    for limit in (0, 21):
        with pytest.raises(ValueError, match="limit"):
            library.search("tenant-1", "appeal", limit)
    assert library.search("tenant-1", "what is the?") == []
    assert len(library.search("tenant-1", "appeal decision reviewer", 1)) == 1
    empty = PolicyLibrary([], HashingEmbedder(), QdrantClient(":memory:"))
    assert empty.search("tenant-1", "appeal") == []


def test_indexing_again_drops_passages_that_are_gone():
    client = QdrantClient(":memory:")
    kept = chunk("*", "Kept.", "b")
    old = PolicyLibrary([chunk("*", "Old rule."), kept], HashingEmbedder(), client)
    new = PolicyLibrary([kept], HashingEmbedder(), client)
    assert old.index() and new.index()
    assert client.count(new.collection).count == 1


class BrokenClient:
    def __init__(self):
        self.calls = 0

    def collection_exists(self, name):
        self.calls += 1
        raise ConnectionError("vector store is down")


def test_word_search_goes_on_while_qdrant_is_down(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: clock.now, now=1000.0)
    monkeypatch.setattr(policy_retrieval, "time", clock)
    client = BrokenClient()
    library = PolicyLibrary(load_policies(ROOT / "policies"), HashingEmbedder(), client)
    assert library.index() is False
    assert sections(library, "Who decides an appeal?")
    assert client.calls == 1  # it is not asked again for every search
    clock.now += 61
    library.client = QdrantClient(":memory:")
    best = library.search("tenant-1", "extra time on the timer", 1)
    assert best[0].score == 1  # first in both searches, so vectors are back


def test_a_failing_vector_query_does_not_fail_the_search(library):
    broken = PolicyLibrary(
        list(library.chunks.values()), HashingEmbedder(), QdrantClient(":memory:")
    )
    broken.index()
    broken.client.delete_collection(broken.collection)
    assert sections(broken, "Who decides an appeal?")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("# No header", "header"),
        ("---\nid: a\ntitle: A\n---\n## S\ntext", "tenant_id"),
    ],
)
def test_broken_policy_files_are_named(tmp_path, text, message):
    (tmp_path / "bad.md").write_text(text)
    with pytest.raises(ValueError, match=f"bad.md: .*{message}"):
        load_policies(tmp_path)


def test_long_sections_are_split_and_repeated_headings_are_kept():
    paragraph = "word " * 120
    chunks = parse_policy(
        "---\nid: a\ntitle: A\ntenant_id: t\n---\nintro\n"
        f"## Long\n{paragraph}\n\n{paragraph}\n\n{paragraph}\n## Same\none\n## Same\ntwo\n"
    )
    assert [c.section for c in chunks] == ["Long", "Long", "Same", "Same"]
    assert len({c.point_id for c in chunks}) == 4


def test_words_and_vectors():
    assert words("The students were appealing the policies!") == ["student", "appeal", "policy"]
    assert words("stopped") == words("stops") == words("stop")
    first, second, empty = np.array(HashingEmbedder().embed(["low light", "low light", "the"]))
    np.testing.assert_array_equal(first, second)
    assert np.linalg.norm(first) == pytest.approx(1)
    assert not empty.any()


def test_a_model_that_cannot_be_loaded_does_not_stop_the_service(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)  # as without the extra
    library = build_library(ROOT / "policies", embedding_model="Example/Mini-LM")
    assert isinstance(library.embedder, HashingEmbedder)
    assert sections(library, "Who decides an appeal?")
    assert "Example/Mini-LM" in caplog.text


def test_a_sentence_transformers_model_can_be_chosen(monkeypatch):
    """Uses a stand-in, since the real models could not be downloaded here."""

    class FakeTransformer:
        def __init__(self, name):
            self.name = name

        def get_sentence_embedding_dimension(self):
            return 1024

        def encode(self, texts, normalize_embeddings):
            assert normalize_embeddings
            return np.array(HashingEmbedder().embed(texts))

    module = SimpleNamespace(SentenceTransformer=FakeTransformer)
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    library = build_library(ROOT / "policies", embedding_model="Example/Mini-LM")
    assert isinstance(library.embedder, SentenceTransformerEmbedder)
    assert library.collection == "exam-policies-example-mini-lm"
    assert sections(library, "Who decides an appeal?")
