# Author: Animesh Kumar Dubey
"""The lakehouse logic without Spark: the Gold query runs on SQLite instead."""

import hashlib
import json
import re
import sqlite3

import lakehouse_logic as logic
import numpy as np
import pytest

from ai_risk.evaluation import release_gate
from ai_risk.features import OPTIONAL_SIGNALS, TOTAL_FIELDS
from ai_risk.model import AdditiveModel
from ai_risk.synthetic import simulate
from ai_risk.train import train_and_evaluate
from tests.conftest import ROOT, session

pytestmark = pytest.mark.unit
DECISION, OPENED, DECIDED = logic.OUTCOME_TOPICS


def test_every_topic_is_in_the_contract():
    contract = (ROOT / "docs/api-contracts.md").read_text(encoding="utf-8")
    for topic in logic.TOPICS:
        assert f"`{topic}`" in contract


def test_payload_columns_match_the_contract():
    contract = (ROOT / "docs/api-contracts.md").read_text(encoding="utf-8")
    window = json.loads(re.search(r"```json\n(\{\"sequence\".*?\})\n```", contract, re.S)[1])
    summed = {name for name in window if name.endswith(("_seconds", "_count"))}
    expected = (summed - {"duration_seconds"}) | {"observed_seconds", "typing_rhythm_shift"}
    assert set(TOTAL_FIELDS) == expected
    for name in TOTAL_FIELDS:
        assert f"{name}: DOUBLE" in logic.FEATURES_PAYLOAD_DDL


@pytest.fixture
def silver():
    """SQLite tables shaped like the Silver tables, with a stand-in for Spark's sha2."""
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    database.create_function(
        "sha2", 2, lambda text, bits: hashlib.new(f"sha{bits}", text.encode()).hexdigest()
    )
    columns = ["tenant_id", "exam_id", "attempt_id", "window_sequence", "occurred_at"]
    columns += [*logic.ACTIVE_COLUMNS, *logic.SESSION_COLUMNS]
    database.execute(f"CREATE TABLE features ({', '.join(columns)})")
    database.execute(
        "CREATE TABLE outcomes (tenant_id, attempt_id, event_type, outcome, occurred_at)"
    )
    database.execute("CREATE TABLE approved (tenant_id)")
    database.execute("INSERT INTO approved VALUES ('t1'), ('t1')")

    def features(attempt, window=1, tenant="t1", **changes):
        row = dict.fromkeys(columns, 1) | {
            name: value for name, value in session(**changes).items() if name in columns
        }
        row |= {"tenant_id": tenant, "exam_id": "e1", "attempt_id": attempt}
        row |= {"window_sequence": window, "occurred_at": f"2026-01-01T00:{window:02}"}
        database.execute(
            f"INSERT INTO features VALUES ({', '.join('?' * len(columns))})",
            [row[name] for name in columns],
        )

    def outcome(attempt, topic, value=None, at="2026-01-02", tenant="t1"):
        database.execute(
            "INSERT INTO outcomes VALUES (?, ?, ?, ?, ?)", (tenant, attempt, topic, value, at)
        )

    def gold():
        return database.execute(
            logic.review_features_sql("features", "outcomes", "approved")
        ).fetchall()

    yield features, outcome, gold
    database.close()


def test_gold_has_the_last_totals_of_a_reviewed_attempt_and_no_ids(silver):
    features, outcome, gold = silver
    for window in (1, 3, 2):
        features("a1", window, paste_count=window)
    features("not-reviewed")
    outcome("a1", DECISION, "confirmed_violation")
    [row] = gold()
    assert row["paste_count"] == 3
    assert row["human_outcome"] == "confirmed_violation"
    expected = {"exam_key", "human_outcome", *logic.ACTIVE_COLUMNS, *logic.SESSION_COLUMNS}
    assert set(row.keys()) == expected
    assert row["exam_key"] == hashlib.sha256(b"t1/e1").hexdigest()


@pytest.mark.parametrize(
    ("events", "label"),
    [
        ([(DECISION, "no_action")], "no_action"),
        ([(DECISION, "needs_follow_up")], None),
        ([(DECISION, "confirmed_violation"), (OPENED, None)], None),
        ([(DECISION, "confirmed_violation"), (OPENED, None), (DECIDED, "upheld")],
         "confirmed_violation"),
        ([(DECISION, "confirmed_violation"), (OPENED, None), (DECIDED, "overturned")],
         "no_action"),
        ([], None),
    ],
)  # fmt: skip
def test_the_label_is_what_people_finally_decided(silver, events, label):
    features, outcome, gold = silver
    features("a1")
    for day, (topic, value) in enumerate(events, start=2):
        outcome("a1", topic, value, at=f"2026-01-0{day}")
    assert [row["human_outcome"] for row in gold()] == ([label] if label else [])


@pytest.mark.regression
def test_only_tenants_that_approved_training_are_used(silver):
    features, outcome, gold = silver
    features("a1", tenant="t2")
    outcome("a1", DECISION, "no_action", tenant="t2")
    # The same attempt ID in another tenant must not lend its outcome.
    features("a1", tenant="t1")
    assert gold() == []


def test_one_exam_is_never_split():
    keys = np.repeat([f"exam-{i}" for i in range(50)], 7)
    parts = logic.split_by_exam(keys)
    assert (np.sum(list(parts.values()), axis=0) == 1).all()
    exams = [set(keys[rows]) for rows in parts.values()]
    assert [len(part) for part in exams] == [30, 10, 10]
    assert not (exams[0] & exams[1] or exams[0] & exams[2] or exams[1] & exams[2])


def gold_columns(n: int) -> dict[str, np.ndarray]:
    sessions = simulate(n, seed=9)
    return {
        **sessions.totals(),
        **{f"{signal}_active": sessions.active[signal] for signal in OPTIONAL_SIGNALS},
        "exam_key": np.array([f"exam-{i % 60}" for i in range(n)]),
        "human_outcome": np.where(sessions.violation, "confirmed_violation", "no_action"),
    }


def test_gold_rows_train_the_same_model_with_the_same_gate():
    data = logic.reviewed_datasets(gold_columns(9000))
    assert set(data) == {"train", "calibration", "test"}
    model, report = train_and_evaluate(
        data["train"],
        data["calibration"],
        data["test"],
        epochs=4,
        bootstrap_rounds=2,
        data_note="human-reviewed",
    )
    assert AdditiveModel.from_json(json.dumps(model)).evaluation["data"] == "human-reviewed"
    assert set(report["groups"]) == {"lighting", "network", "camera"}
    assert report["behaviours"] == {}
    assert isinstance(release_gate(report), list)


def test_too_few_reviews_stop_the_training():
    with pytest.raises(ValueError, match="not enough reviewed sessions"):
        logic.reviewed_datasets(gold_columns(500))


@pytest.mark.parametrize("name", ["events_to_lakehouse", "train_review_triage"])
def test_the_spark_scripts_are_valid_python(name):
    path = ROOT / f"data-platform/databricks/{name}.py"
    compile(path.read_text(encoding="utf-8"), str(path), "exec")
