<!-- Author: Animesh Kumar Dubey -->
# Lakehouse and training on reviewed data

Two jobs for Databricks, and the logic they share.

| File | What it does |
|---|---|
| `databricks/events_to_lakehouse.py` | Copies the Kafka events into Bronze, Silver and Gold Delta tables |
| `databricks/train_review_triage.py` | Trains the risk model on `gold.approved_review_features` and logs a candidate to MLflow |
| `databricks/lakehouse_logic.py` | Topics, column types, the Gold query and the train/test split, all without Spark |

## Tables

| Table | Content |
|---|---|
| `bronze.exam_events` | Every event as it arrived, payload kept as JSON text |
| `silver.exam_events` | Event headers without repeats, for counting |
| `silver.proctor_features` | Session totals from `proctor.features.v1`, one typed column each |
| `silver.review_outcomes` | Decisions, opened appeals and appeal decisions, without reviewer IDs |
| `gold.approved_review_features` | One row per reviewed attempt with the final human outcome |
| `gold.exam_attempt_daily` | Attempts and review cases per tenant and day |
| `governance.training_approved_tenants` | Tenants that approved training. Empty until a data owner adds one |

How a label is made: a confirmed violation counts as one, no action does not, an overturned decision
counts as no action. Attempts with an open appeal or that need follow up are left out.

The training job uses `ai_risk.features`, `ai_risk.train` and the same release gate as the local
command. A model that fails the gate stops the job. One that passes is only a candidate, and a
person has to approve it.

## What was tested and what was not

Tested without Databricks (`tests/unit/test_lakehouse.py`): the topic list against the API contract,
the Gold query on SQLite with a stand-in for `sha2`, the split, the group columns and a small
training run from Gold-shaped rows.

Not tested, because it needs Databricks and credentials: the two Spark scripts as a whole, reading
Kafka, the JSON schemas in Spark, streaming checkpoints, Unity Catalog permissions, and MLflow on
Databricks. Try them in a development workspace first.

## Before any real use

- **Only reviewed sessions have a label.** Most of them were flagged by an earlier model, so a
  model trained on them learns that model's blind spots. Open a random sample of cases by hand
  (`POST /v1/reviews`) and include them.
- **The split is by exam.** Events hold no student ID, so attempts by one student in two exams can
  end up on both sides.
- **False positives are counted at the end of a session here,** because Gold keeps only the last
  totals. During an exam a session is scored after every window, which flags more students. On
  the simulated data the difference was about tenfold, so check the threshold on whole sessions.
- **No skin tone or disability is stored,** so fairness for those groups needs its own study with
  consent.
- Retention and deletion have to be set on the tables. Nothing here deletes data.
