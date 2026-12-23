-- Author: Animesh Kumar Dubey
-- ops schema, owned by crew-ops-api. Statements copied from contracts/database.sql.
CREATE SCHEMA IF NOT EXISTS ops;

CREATE TABLE ops.scenario (
  scenario_id  TEXT PRIMARY KEY,
  cluster_id   TEXT NOT NULL,
  risk_ids     TEXT[] NOT NULL,
  crew_ids     TEXT[] NOT NULL,
  status       TEXT NOT NULL,   -- REQUESTED | OPTIONS_READY | NO_LEGAL_PLAN | APPLIED | REJECTED
  deadline     TIMESTAMPTZ NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  version      BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE ops.recovery_option (
  option_id     TEXT PRIMARY KEY,
  scenario_id   TEXT NOT NULL REFERENCES ops.scenario(scenario_id),
  rank          INTEGER NOT NULL,
  cost          DOUBLE PRECISION NOT NULL,
  robustness    DOUBLE PRECISION NOT NULL,
  crews_changed INTEGER NOT NULL DEFAULT 0,
  changes       JSONB NOT NULL,
  explanation   TEXT
);
CREATE TABLE ops.decision (
  decision_id     TEXT PRIMARY KEY,
  scenario_id     TEXT NOT NULL REFERENCES ops.scenario(scenario_id),
  option_id       TEXT NOT NULL REFERENCES ops.recovery_option(option_id),
  decided_by      TEXT NOT NULL,
  decided_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  idempotency_key TEXT NOT NULL UNIQUE,
  outcome         TEXT NOT NULL,  -- APPLIED | REJECTED_GUARD | REJECTED_VERSION
  detail          JSONB
);
CREATE TABLE ops.audit_event (
  id        BIGSERIAL PRIMARY KEY,
  at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor     TEXT NOT NULL,
  action    TEXT NOT NULL,
  subject   TEXT NOT NULL,
  detail    JSONB,
  prev_hash TEXT NOT NULL,
  hash      TEXT NOT NULL
);
CREATE TABLE ops.change_request (
  request_id   TEXT PRIMARY KEY,
  kind         TEXT NOT NULL,    -- RULE_SET | MODEL_PROMOTION
  subject      TEXT NOT NULL,    -- rule_set_id:version or model:version
  requested_by TEXT NOT NULL,
  approved_by  TEXT,
  status       TEXT NOT NULL,    -- PENDING | APPROVED
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
