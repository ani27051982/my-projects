#!/bin/sh
# Author: Animesh Kumar Dubey
# Runs once, on an empty data volume: extra databases for MLflow and Airflow next to crewops.
set -eu
for db in mlflow airflow; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -c "CREATE DATABASE $db OWNER $POSTGRES_USER"
done
