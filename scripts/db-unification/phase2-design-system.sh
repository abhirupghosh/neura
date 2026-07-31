#!/usr/bin/env bash
# NEURA-703 / ADR-0027 — Phase 2: move the design-system tables into a
# `design_system` schema of the main app DB.
#
# Usage:
#   MAIN_DSN=postgresql://...  DS_DSN=postgresql://...  ./phase2-design-system.sh
#
# Strategy: rename the source DB's `public` schema to `design_system`
# IN PLACE, then dump that schema and restore it into the main DB. The
# rename means pg_dump emits fully-qualified `design_system.*` DDL — no
# fragile sed rewriting. The old DB is retired after this phase, so the
# in-place rename is acceptable; consumers are repointed at the end.
#
# NOT idempotent — one-shot data move. Re-running after a partial failure:
# drop the design_system schema from the main DB first
# (`DROP SCHEMA design_system CASCADE` on MAIN_DSN) and start over.
set -euo pipefail

: "${MAIN_DSN:?set MAIN_DSN}"
: "${DS_DSN:?set DS_DSN}"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

echo "== 0/6 guard: design_system schema must not already exist in main DB =="
if [ "$(psql "$MAIN_DSN" -X -A -t -c "SELECT count(*) FROM pg_namespace WHERE nspname='design_system'")" != "0" ]; then
  echo "ABORT: design_system schema already exists in the main DB." >&2
  exit 1
fi

echo "== 1/6 rename public -> design_system in the source DB =="
psql "$DS_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
ALTER SCHEMA public RENAME TO design_system;
CREATE SCHEMA public;
SQL

echo "== 2/6 dump the design_system schema =="
pg_dump "$DS_DSN" \
  --schema=design_system \
  --no-owner --no-privileges \
  --format=custom \
  --file="$WORK/design_system.dump"
echo "  dumped: $(du -h "$WORK/design_system.dump" | cut -f1)"

echo "== 3/6 restore into the main DB =="
pg_restore "$MAIN_DSN" \
  --no-owner --no-privileges \
  --exit-on-error \
  "$WORK/design_system.dump"

echo "== 4/6 refresh materialized views =="
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
SET search_path TO design_system, public;
DO $$
DECLARE mv RECORD;
BEGIN
    FOR mv IN
        SELECT schemaname, matviewname FROM pg_matviews
         WHERE schemaname = 'design_system'
    LOOP
        EXECUTE format('REFRESH MATERIALIZED VIEW %I.%I', mv.schemaname, mv.matviewname);
        RAISE NOTICE 'refreshed %.%', mv.schemaname, mv.matviewname;
    END LOOP;
END
$$;
SQL

echo "== 5/6 roles + search_path for external consumers =="
# design_system_reader is cluster-level (same Railway instance), so it
# already exists; scope it to the new schema. ALTER ROLE ... SET makes
# unqualified queries from dss build scripts + sync-design-tokens.ts
# resolve without any change on their side.
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'design_system_reader') THEN
        GRANT USAGE ON SCHEMA design_system TO design_system_reader;
        GRANT SELECT ON ALL TABLES IN SCHEMA design_system TO design_system_reader;
        ALTER DEFAULT PRIVILEGES IN SCHEMA design_system
            GRANT SELECT ON TABLES TO design_system_reader;
        ALTER ROLE design_system_reader SET search_path = design_system, public;
        RAISE NOTICE 'design_system_reader scoped to design_system schema';
    ELSE
        RAISE NOTICE 'role design_system_reader not found — create + grant manually';
    END IF;
END
$$;
SQL

echo "== 6/6 verify =="
psql "$MAIN_DSN" -X -A -t -c "SET search_path TO design_system,public; SELECT 'components='||count(*) FROM components" || true
psql "$MAIN_DSN" -X -A -t -c "SELECT 'matviews='||count(*) FROM pg_matviews WHERE schemaname='design_system'"

cat <<'NEXT'

Phase 2 data move complete. Now:
  1. infisical secrets set --env=prod DESIGN_SYSTEM_DATABASE_URL=<main DB DSN with the design_system_reader role for read paths, or the app role — value only, variable name unchanged>
  2. Redeploy / restart neura-api.
  3. Verify:  GET /api/design-system/* ; the design-system MCP tools;
              a dss `build:screens` run; `frontend/scripts/sync-design-tokens.ts`.
  4. Update the dss repo + teammates' root .env.local DSN values.
  5. After a soak period, drop the old database:
       (from the Railway Postgres service)  DROP DATABASE design_system;
NEXT
