#!/bin/bash
# Runs once, when Postgres starts with an empty data volume.
# Applies db/migrations/*.sql in name order, then db/seed.sql (unless SEED_DATA=false).
# To re-run on an existing stack: docker compose down -v && docker compose up
set -euo pipefail

run_sql() {
  echo "initdb: applying $1"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$1"
}

for f in /db/migrations/*.sql; do
  run_sql "$f"
done

if [ -n "${RAG_READER_PASSWORD:-}" ]; then
  run_sql /db/configure_rag_reader.sql
fi

if [ "${SEED_DATA:-true}" = "true" ]; then
  run_sql /db/seed.sql
  # Optional demo data: two weeks of sales and the replay sample for suggestions.
  if [ "${DEMO_DATA:-false}" = "true" ]; then
    run_sql /db/demo_history.sql
    run_sql /db/demo_suggestions.sql
  fi
fi
