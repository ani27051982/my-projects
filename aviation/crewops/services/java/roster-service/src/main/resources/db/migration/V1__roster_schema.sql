-- Author: Animesh Kumar Dubey
-- roster schema, owned by roster-service. Statements copied from contracts/database.sql.
CREATE SCHEMA IF NOT EXISTS roster;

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

-- A fresh database starts at roster version 0; the Python loader may bump it.
INSERT INTO roster.roster_state (id, version) VALUES (1, 0) ON CONFLICT (id) DO NOTHING;
