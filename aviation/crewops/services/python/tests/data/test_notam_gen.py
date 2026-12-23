# Author: Animesh Kumar Dubey
from collections import Counter
from datetime import datetime

from crewops.common.paths import project_root
from crewops.data.notam_gen import RUNWAYS, TYPES, NotamGenerator, generate, read_jsonl, write_jsonl
from crewops.notam.schema import ParsedNotam


def test_same_seed_same_notams_and_different_seed_differs():
    assert [e.text for e in generate(20, 11)] == [e.text for e in generate(20, 11)]
    assert [e.text for e in generate(20, 11)] != [e.text for e in generate(20, 12)]


def test_every_gold_label_is_a_valid_parsed_notam():
    examples = generate(300)
    ids = set()
    for ex in examples:
        gold = ParsedNotam.model_validate(ex.gold | {"confidence": 1.0})
        assert gold.end > gold.start
        assert f"A) {gold.airport}" in ex.text and ex.text.startswith(gold.notam_id)
        if gold.runway and "/" in gold.runway:
            assert gold.runway in RUNWAYS[gold.airport]
        elif gold.runway:
            assert any(gold.runway in pair.split("/") for pair in RUNWAYS[gold.airport])
        ids.add(gold.notam_id)
    assert len(ids) == 300
    kinds = Counter(ex.gold["type"] for ex in examples)
    assert set(TYPES) <= set(kinds) and "AD_CLOSED" in kinds
    assert any(ex.gold["end_estimated"] for ex in examples)


def test_jsonl_round_trip(tmp_path):
    examples = NotamGenerator(seed=2, base=datetime(2027, 1, 1)).many(5)
    path = write_jsonl(examples, tmp_path / "x.jsonl")
    assert read_jsonl(path) == examples
    assert examples[0].to_json()["gold"]["start"].startswith("2027-")


def test_committed_labelled_set_matches_the_generator():
    path = project_root() / "ml" / "data" / "notams-300.jsonl"
    assert read_jsonl(path) == generate(300, 7)


def test_q_line_position_rounds_minutes_and_hemispheres(monkeypatch):
    from crewops.data import notam_gen

    fake = {
        "KEDG": {"lat": "33.99999", "lon": "-84.99999"},  # 59.9994' rounds up to the next whole degree
        "YSYD": {"lat": "-33.5", "lon": "151.25"},
    }
    monkeypatch.setattr(notam_gen, "_icao_db", lambda: fake)
    assert notam_gen._coords("KEDG") == "3400N08500W"
    assert notam_gen._coords("YSYD") == "3330S15115E"
    assert notam_gen._coords("ZZZZ") == "0000N00000W"  # not in the database: a stand-in position
