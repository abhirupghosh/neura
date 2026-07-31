#!/usr/bin/env bash
# NEURA-703 / ADR-0027 — preflight for the DB unification cutover.
#
# Usage:
#   MAIN_DSN=postgresql://...  DS_DSN=postgresql://...  ./preflight.sh
#
# Both DSNs must be plain postgresql:// (no +asyncpg) and reachable from
# this shell — from a Railway-linked shell use `railway run`, or use the
# public proxy DSNs.
set -euo pipefail

: "${MAIN_DSN:?set MAIN_DSN to the main app DB DSN}"
: "${DS_DSN:?set DS_DSN to the design_system DB DSN}"

q() { psql "$1" -X -A -t -c "$2"; }

echo "== instance identity (both DSNs must land on the same instance) =="
echo "  main: $(q "$MAIN_DSN" "SELECT system_identifier FROM pg_control_system()")"
echo "  ds:   $(q "$DS_DSN"   "SELECT system_identifier FROM pg_control_system()")"

echo "== connection budget =="
echo "  max_connections:  $(q "$MAIN_DSN" 'SHOW max_connections')"
echo "  current backends: $(q "$MAIN_DSN" 'SELECT count(*) FROM pg_stat_activity')"

echo "== design_system DB: legacy agent_workbench rows =="
for t in pr_link pr_evidence agent_learning schema_migrations; do
  c=$(q "$DS_DSN" "SELECT count(*) FROM agent_workbench.$t" 2>/dev/null || echo "MISSING")
  echo "  agent_workbench.$t: $c"
done

echo "== design_system DB: design-system tables (public schema) =="
for t in components sections screens pages flows design_tokens prototypes block_code; do
  c=$(q "$DS_DSN" "SELECT count(*) FROM public.$t" 2>/dev/null || echo "MISSING")
  echo "  public.$t: $c"
done

echo "== main DB: 044 consolidated tables (expected present, likely empty) =="
for t in learning link; do
  c=$(q "$MAIN_DSN" "SELECT count(*) FROM agent_workbench.$t" 2>/dev/null || echo "MISSING")
  echo "  agent_workbench.$t: $c"
done

echo "== main DB: collisions for phase 2 (design_system schema must not exist yet) =="
q "$MAIN_DSN" "SELECT COALESCE(string_agg(nspname, ', '), 'none') FROM pg_namespace WHERE nspname = 'design_system'"

echo "== main DB: pgcrypto =="
q "$MAIN_DSN" "SELECT extname FROM pg_extension WHERE extname = 'pgcrypto'"

echo "preflight complete"
