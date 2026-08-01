#!/usr/bin/env bash
# NEURA-703 / ADR-0027 — preflight for the DB unification cutover.
# Every check is a HARD GATE (adversarial review finding: a preflight that
# only reports never stops a bad cutover). Exits non-zero on any failure.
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

q() { psql "$1" -X -A -t -v ON_ERROR_STOP=1 -c "$2"; }
fail() { echo "PREFLIGHT FAILED: $*" >&2; exit 1; }

echo "== DSN identity =="
MAIN_DB=$(q "$MAIN_DSN" "SELECT current_database()")
DS_DB=$(q "$DS_DSN" "SELECT current_database()")
echo "  main db: $MAIN_DB   ds db: $DS_DB"
[ "$MAIN_DB" != "$DS_DB" ] || fail "both DSNs point at database '$MAIN_DB'"
q "$MAIN_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='users'" \
  | grep -q 1 || fail "MAIN_DSN lacks public.users — not the main app DB (swapped DSNs?)"
q "$DS_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='components'" \
  | grep -q 1 || fail "DS_DSN lacks public.components — not the design-system DB (swapped DSNs?)"

echo "== instance identity (needs superuser/pg_monitor; export SKIP_IDENTITY=1 with a scoped role) =="
if [ "${SKIP_IDENTITY:-0}" != "1" ]; then
  M=$(q "$MAIN_DSN" "SELECT system_identifier FROM pg_control_system()") \
    || fail "pg_control_system() denied — re-run with SKIP_IDENTITY=1 or a pg_monitor role"
  D=$(q "$DS_DSN" "SELECT system_identifier FROM pg_control_system()")
  echo "  main=$M ds=$D"
  [ "$M" = "$D" ] || fail "DSNs land on DIFFERENT instances — same-host dump/restore assumptions do not hold"
fi

echo "== connection budget =="
MAXC=$(q "$MAIN_DSN" 'SHOW max_connections')
CURC=$(q "$MAIN_DSN" 'SELECT count(*) FROM pg_stat_activity')
echo "  max_connections=$MAXC current=$CURC"
[ $((MAXC - CURC)) -ge 40 ] || fail "less than 40 connections of headroom ($CURC/$MAXC) — pools sum to ~40"

echo "== client tooling =="
SERVER_MAJOR=$(q "$MAIN_DSN" "SHOW server_version" | cut -d. -f1)
CLIENT_MAJOR=$(pg_dump --version | grep -oE '[0-9]+' | head -1)
echo "  server=v$SERVER_MAJOR pg_dump=v$CLIENT_MAJOR"
[ "$CLIENT_MAJOR" -ge "$SERVER_MAJOR" ] \
  || echo "  WARN: pg_dump older than server — phase 1 does not need it (psql \\copy), phase 2 DOES"

echo "== phase-1 sources (design_system DB) =="
for t in pr_link pr_evidence agent_learning; do
  c=$(q "$DS_DSN" "SELECT count(*) FROM agent_workbench.$t" 2>/dev/null) \
    || fail "design_system DB is missing agent_workbench.$t"
  echo "  agent_workbench.$t: $c"
done

echo "== phase-1 destination (main DB, created by Alembic 044+065) =="
for t in learning link pr_link pr_evidence agent_learning; do
  c=$(q "$MAIN_DSN" "SELECT count(*) FROM agent_workbench.$t" 2>/dev/null) \
    || fail "main DB is missing agent_workbench.$t — run 'alembic upgrade head' (065) first"
  echo "  agent_workbench.$t: $c"
done

echo "== phase-2 destination =="
[ "$(q "$MAIN_DSN" "SELECT count(*) FROM pg_namespace WHERE nspname='design_system'")" = "0" ] \
  || fail "design_system schema already exists in the main DB"
q "$MAIN_DSN" "SELECT extname FROM pg_extension WHERE extname='pgcrypto'" | grep -q pgcrypto \
  || fail "pgcrypto missing from the main DB"

echo "PREFLIGHT PASSED"
