#!/bin/sh
# Runs once, when the PostgreSQL volume is empty.
set -e
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -v pw="$GRAFANA_DB_PASSWORD" <<'SQL'
CREATE DATABASE airflow;
CREATE ROLE grafana_reader LOGIN PASSWORD :'pw';
GRANT pg_read_all_data TO grafana_reader;
SQL
