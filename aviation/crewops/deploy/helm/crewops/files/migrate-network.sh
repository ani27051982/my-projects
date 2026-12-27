#!/bin/sh
# Author: Animesh Kumar Dubey
# Creates the network schema from contracts/database.sql, the part the Python services own.
# roster and ops are left to roster-service and crew-ops-api, which migrate them with Flyway on start.
# Safe to run again: it does nothing once network.airport exists. The Helm chart ships a copy (its setup Job), which
# connects with POSTGRES_DSN; here the PG* variables do.
set -eu
: "${PGHOST:=postgres}" "${PGUSER:=crewops}" "${PGDATABASE:=crewops}"
export PGHOST PGUSER PGDATABASE
DB="${POSTGRES_DSN:-$PGDATABASE}"

if [ "$(psql -d "$DB" -tAc "SELECT to_regclass('network.airport') IS NOT NULL")" = "t" ]; then
  echo "network schema already present"
  exit 0
fi

# The network section runs from its header line to the roster header.
sed -n '/^CREATE SCHEMA IF NOT EXISTS network;/p; /^-- network (Python)/,/^-- roster (roster-service)/p' /contracts/database.sql \
  > /tmp/network.sql
psql -d "$DB" -v ON_ERROR_STOP=1 --single-transaction -f /tmp/network.sql
# Partitioned tables take no rows until a partition exists; a default partition keeps local runs simple.
psql -d "$DB" -v ON_ERROR_STOP=1 <<'SQL'
CREATE TABLE IF NOT EXISTS network.flight_status_default PARTITION OF network.flight_status DEFAULT;
CREATE TABLE IF NOT EXISTS network.delay_prediction_default PARTITION OF network.delay_prediction DEFAULT;
SQL
echo "network schema created"
