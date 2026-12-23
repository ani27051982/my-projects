-- Author: Animesh Kumar Dubey
-- Test-only copy of the network tables roster-service reads (the real ones are migrated by Python).
CREATE SCHEMA IF NOT EXISTS network;
CREATE TABLE IF NOT EXISTS network.airport (
  iata             TEXT PRIMARY KEY,
  icao             TEXT,
  name             TEXT NOT NULL,
  tz               TEXT NOT NULL,
  lat              DOUBLE PRECISION,
  lon              DOUBLE PRECISION,
  hub              BOOLEAN NOT NULL DEFAULT FALSE,
  min_turn_minutes INTEGER NOT NULL DEFAULT 35
);
CREATE TABLE IF NOT EXISTS network.flight_leg (
  leg_id       TEXT PRIMARY KEY,
  tail_no      TEXT NOT NULL,
  flight_no    TEXT NOT NULL,
  origin       TEXT NOT NULL REFERENCES network.airport(iata),
  dest         TEXT NOT NULL REFERENCES network.airport(iata),
  sched_dep    TIMESTAMPTZ NOT NULL,
  sched_arr    TIMESTAMPTZ NOT NULL,
  service_date DATE NOT NULL
);
