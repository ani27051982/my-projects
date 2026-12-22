"""The parts of the lakehouse jobs that need no Spark. Author: Animesh Kumar Dubey.

The Spark scripts next to this file only read, write and call what is here, so the column lists,
the SQL and the split are covered by the normal test run. Fields follow docs/api-contracts.md.
"""

from collections.abc import Mapping

import numpy as np

from ai_risk.evaluation import Dataset
from ai_risk.features import OPTIONAL_SIGNALS, TOTAL_FIELDS

FEATURES_TOPIC = "proctor.features.v1"
OUTCOME_TOPICS = (
    "review.decision.recorded.v1",
    "review.appeal.opened.v1",
    "review.appeal.decided.v1",
)
TOPICS = (
    "exam.draft.created.v1",
    "exam.published.v1",
    "exam.attempt.started.v1",
    "exam.answer.saved.v1",
    "exam.attempt.submitted.v1",
    FEATURES_TOPIC,
    "proctor.signal.generated.v1",
    "review.case.opened.v1",
    *OUTCOME_TOPICS,
)

ENVELOPE_DDL = (
    "event_id STRING, tenant_id STRING, aggregate_id STRING, event_type STRING, "
    "schema_version INT, occurred_at TIMESTAMP"
)
FEATURES_PAYLOAD_DDL = (
    "attempt_id STRING, exam_id STRING, window_sequence BIGINT, active_signals ARRAY<STRING>, "
    f"session STRUCT<{', '.join(f'{name}: DOUBLE' for name in TOTAL_FIELDS)}>"
)
OUTCOME_PAYLOAD_DDL = "attempt_id STRING, outcome STRING"

SESSION_COLUMNS = tuple(TOTAL_FIELDS)
ACTIVE_COLUMNS = tuple(f"{signal}_active" for signal in OPTIONAL_SIGNALS)

# Splits need enough confirmed violations for the numbers to mean anything.
MIN_PER_CLASS = 100


def review_features_sql(
    features: str = "exam_platform.silver.proctor_features",
    outcomes: str = "exam_platform.silver.review_outcomes",
    approved_tenants: str = "exam_platform.governance.training_approved_tenants",
) -> str:
    """One row per reviewed attempt: its last session totals and what people finally decided.

    - Only tenants that approved training are read.
    - An overturned decision counts as no action. While an appeal is open the row is left out.
    - "needs_follow_up" is not a finding, so it is left out.
    - No tenant, student, attempt or reviewer ID is kept, only a hashed exam key for the split.
    """
    columns = ",\n       ".join(f"f.{name}" for name in (*ACTIVE_COLUMNS, *SESSION_COLUMNS))
    return f"""
WITH last_features AS (
  SELECT *, ROW_NUMBER() OVER (
    PARTITION BY tenant_id, attempt_id ORDER BY window_sequence DESC, occurred_at DESC) AS newest
  FROM {features}
),
decisions AS (
  SELECT *, ROW_NUMBER() OVER (
    PARTITION BY tenant_id, attempt_id ORDER BY occurred_at DESC) AS newest
  FROM {outcomes} WHERE event_type = 'review.decision.recorded.v1'
),
appeals AS (
  SELECT *, ROW_NUMBER() OVER (
    PARTITION BY tenant_id, attempt_id ORDER BY occurred_at DESC) AS newest
  FROM {outcomes} WHERE event_type LIKE 'review.appeal.%'
)
SELECT sha2(f.tenant_id || '/' || f.exam_id, 256) AS exam_key,
       {columns},
       CASE WHEN a.outcome = 'overturned' THEN 'no_action' ELSE d.outcome END AS human_outcome
FROM last_features f
JOIN decisions d ON d.tenant_id = f.tenant_id AND d.attempt_id = f.attempt_id AND d.newest = 1
LEFT JOIN appeals a ON a.tenant_id = f.tenant_id AND a.attempt_id = f.attempt_id AND a.newest = 1
WHERE f.newest = 1
  AND f.tenant_id IN (SELECT tenant_id FROM {approved_tenants})
  AND d.outcome IN ('no_action', 'confirmed_violation')
  AND (a.event_type IS NULL OR a.event_type = 'review.appeal.decided.v1')
""".strip()


def split_by_exam(exam_key: np.ndarray, seed: int = 2026) -> dict[str, np.ndarray]:
    """60/20/20 split that never puts one exam in two parts."""
    exams, membership = np.unique(exam_key, return_inverse=True)
    place = np.random.default_rng(seed).permutation(len(exams)) / max(len(exams), 1)
    position = place[membership]
    return {
        "train": position < 0.6,
        "calibration": (position >= 0.6) & (position < 0.8),
        "test": position >= 0.8,
    }


def reviewed_datasets(columns: Mapping[str, np.ndarray], seed: int = 2026) -> dict[str, Dataset]:
    """Turn gold.approved_review_features into the datasets that ai_risk.train takes.

    Only conditions that were measured can be compared. The platform stores no skin tone and no
    disability, so fairness for those groups needs a separate, consented study.
    """
    totals = {name: np.asarray(columns[name], dtype=float) for name in SESSION_COLUMNS}
    active = {
        signal: np.asarray(columns[f"{signal}_active"], dtype=bool) for signal in OPTIONAL_SIGNALS
    }
    label = np.asarray(columns["human_outcome"]) == "confirmed_violation"
    dark = totals["low_light_seconds"] / np.maximum(totals["camera_seconds"], 1.0)
    groups = {
        "lighting": np.select([dark > 0.5, dark > 0.1], ["poor", "mixed"], "good"),
        "network": np.where(totals["network_drop_count"] >= 3, "weak", "stable"),
        "camera": np.where(active["camera"], "on", "off"),
    }
    datasets = {}
    for name, rows in split_by_exam(np.asarray(columns["exam_key"]), seed).items():
        violations = int(label[rows].sum())
        if min(violations, int(rows.sum()) - violations) < MIN_PER_CLASS:
            raise ValueError(f"not enough reviewed sessions in the {name} split to train a model")
        datasets[name] = Dataset(
            totals={key: values[rows] for key, values in totals.items()},
            active={key: values[rows] for key, values in active.items()},
            label=label[rows],
            groups={key: values[rows] for key, values in groups.items()},
        )
    return datasets
