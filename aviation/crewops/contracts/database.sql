-- Author: Animesh Kumar Dubey
-- Reference schema for CrewOps. Each schema has one owning service that migrates it:
--   network  -> Python: migrate-network.sh makes the tables from this file, `crewops roster seed` fills airport and
--               flight_leg; nothing writes the other four yet
--   roster   -> roster-service (Flyway, Java)
--   ops      -> crew-ops-api (Flyway, Java)
-- Other services may read another schema but never write it.

CREATE SCHEMA IF NOT EXISTS network;
CREATE SCHEMA IF NOT EXISTS roster;
CREATE SCHEMA IF NOT EXISTS ops;

-- network (Python) ----------------------------------------------------------
CREATE TABLE network.airport (
  iata             TEXT PRIMARY KEY,
  icao             TEXT,
  name             TEXT NOT NULL,
  tz               TEXT NOT NULL,
  lat              DOUBLE PRECISION,
  lon              DOUBLE PRECISION,
  hub              BOOLEAN NOT NULL DEFAULT FALSE,
  min_turn_minutes INTEGER NOT NULL DEFAULT 35
);
CREATE TABLE network.flight_leg (
  leg_id       TEXT PRIMARY KEY,
  tail_no      TEXT NOT NULL,
  flight_no    TEXT NOT NULL,
  origin       TEXT NOT NULL REFERENCES network.airport(iata),
  dest         TEXT NOT NULL REFERENCES network.airport(iata),
  sched_dep    TIMESTAMPTZ NOT NULL,
  sched_arr    TIMESTAMPTZ NOT NULL,
  service_date DATE NOT NULL
);
CREATE INDEX flight_leg_tail_dep ON network.flight_leg (tail_no, sched_dep);
CREATE TABLE network.flight_status (
  leg_id      TEXT NOT NULL,
  observed_at TIMESTAMPTZ NOT NULL,
  est_dep     TIMESTAMPTZ,
  est_arr     TIMESTAMPTZ,
  act_dep     TIMESTAMPTZ,
  act_arr     TIMESTAMPTZ,
  status      TEXT NOT NULL
) PARTITION BY RANGE (observed_at);
CREATE TABLE network.model_run (
  run_id        TEXT PRIMARY KEY,
  as_of         TIMESTAMPTZ NOT NULL,
  model_version TEXT NOT NULL,
  baseline      BOOLEAN NOT NULL DEFAULT FALSE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE network.delay_prediction (
  run_id      TEXT NOT NULL,
  leg_id      TEXT NOT NULL,
  horizon_min INTEGER NOT NULL,
  p10 REAL NOT NULL, p50 REAL NOT NULL, p90 REAL NOT NULL,
  as_of       TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (run_id, leg_id, horizon_min, as_of)
) PARTITION BY RANGE (as_of);
CREATE TABLE network.risk_item (
  risk_id     TEXT PRIMARY KEY,
  run_id      TEXT NOT NULL,
  crew_id     TEXT NOT NULL,
  pairing_id  TEXT NOT NULL,
  type        TEXT NOT NULL,
  probability REAL NOT NULL,
  cluster_id  TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX risk_item_run_prob ON network.risk_item (run_id, probability DESC);

-- roster (roster-service) ----------------------------------------------------
CREATE TABLE roster.crew_member (
  crew_id        TEXT PRIMARY KEY,
  base           TEXT NOT NULL,
  rank           TEXT NOT NULL,           -- CAPTAIN | FIRST_OFFICER
  is_reserve     BOOLEAN NOT NULL DEFAULT FALSE,
  qualifications TEXT[] NOT NULL DEFAULT '{}'
);
CREATE TABLE roster.pairing (
  pairing_id   TEXT PRIMARY KEY,
  service_date DATE NOT NULL,
  base         TEXT NOT NULL
);
CREATE TABLE roster.pairing_leg (
  pairing_id TEXT NOT NULL REFERENCES roster.pairing(pairing_id),
  seq        INTEGER NOT NULL,
  leg_id     TEXT NOT NULL,
  deadhead   BOOLEAN NOT NULL DEFAULT FALSE,
  cancelled  BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (pairing_id, seq)
);
CREATE TABLE roster.assignment (
  assignment_id  BIGSERIAL PRIMARY KEY,
  crew_id        TEXT NOT NULL REFERENCES roster.crew_member(crew_id),
  pairing_id     TEXT NOT NULL REFERENCES roster.pairing(pairing_id),
  roster_version BIGINT NOT NULL,
  valid_from     TIMESTAMPTZ NOT NULL DEFAULT now(),
  valid_to       TIMESTAMPTZ
);
CREATE UNIQUE INDEX assignment_current ON roster.assignment (crew_id, pairing_id) WHERE valid_to IS NULL;
CREATE INDEX assignment_pairing ON roster.assignment (pairing_id) WHERE valid_to IS NULL;
CREATE TABLE roster.roster_state (id INTEGER PRIMARY KEY CHECK (id = 1), version BIGINT NOT NULL);
CREATE TABLE roster.duty_rule_set (
  rule_set_id TEXT NOT NULL,
  version     INTEGER NOT NULL,
  body        JSONB NOT NULL,
  active      BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (rule_set_id, version)
);
CREATE TABLE roster.applied_option (
  option_id      TEXT PRIMARY KEY,
  roster_version BIGINT NOT NULL,
  applied_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE roster.outbox_event (
  id         BIGSERIAL PRIMARY KEY,
  topic      TEXT NOT NULL,
  msg_key    TEXT NOT NULL,
  payload    JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  sent_at    TIMESTAMPTZ
);
CREATE INDEX outbox_unsent ON roster.outbox_event (id) WHERE sent_at IS NULL;

-- ops (crew-ops-api) ----------------------------------------------------------
CREATE TABLE ops.scenario (
  scenario_id  TEXT PRIMARY KEY,
  cluster_id   TEXT NOT NULL,
  risk_ids     TEXT[] NOT NULL,
  crew_ids     TEXT[] NOT NULL,
  status       TEXT NOT NULL,   -- REQUESTED | OPTIONS_READY | APPLYING | NO_LEGAL_PLAN | EXPIRED | APPLIED | REJECTED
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
  explanation   TEXT,
  superseded    BOOLEAN NOT NULL DEFAULT FALSE   -- replaced by newer plans; kept because a decision names it
);
CREATE TABLE ops.decision (
  decision_id     TEXT PRIMARY KEY,
  scenario_id     TEXT NOT NULL REFERENCES ops.scenario(scenario_id),
  option_id       TEXT REFERENCES ops.recovery_option(option_id),  -- NULL when every plan was rejected
  decided_by      TEXT NOT NULL,
  decided_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  idempotency_key TEXT NOT NULL UNIQUE,
  outcome         TEXT NOT NULL,  -- APPLIED | REJECTED_GUARD | REJECTED_VERSION | INVALID_PLAN | REJECTED
  detail          JSONB,
  reason          TEXT,           -- the controller's reason for REJECTED
  CONSTRAINT decision_option_or_reason
    CHECK ((outcome = 'REJECTED' AND option_id IS NULL AND reason IS NOT NULL)
        OR (outcome <> 'REJECTED' AND option_id IS NOT NULL))
);
CREATE INDEX decision_scenario ON ops.decision (scenario_id);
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
-- Transactional outbox of crew-ops-api (Flyway V2): recovery.requested.v1 and rules.changed.v1 are written
-- in the same transaction as the scenario or approval and published by OpsOutboxRelay. Rows with the topic
-- mlflow.champion are approved model promotions; ModelPromotionRelay moves the alias in MLflow for them.
CREATE TABLE ops.outbox_event (
  id         BIGSERIAL PRIMARY KEY,
  topic      TEXT NOT NULL,
  msg_key    TEXT NOT NULL,
  payload    TEXT NOT NULL,   -- kept byte-for-byte as EventJson wrote it
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  sent_at    TIMESTAMPTZ
);
CREATE INDEX outbox_unsent ON ops.outbox_event (id) WHERE sent_at IS NULL;
CREATE TABLE ops.change_request (
  request_id   TEXT PRIMARY KEY,
  kind         TEXT NOT NULL,    -- RULE_SET | MODEL_PROMOTION
  subject      TEXT NOT NULL,    -- rule_set_id:version or model:version
  requested_by TEXT NOT NULL,
  approved_by  TEXT,
  status       TEXT NOT NULL,    -- PENDING | APPROVED | FAILED (MLflow refused the promotion)
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
