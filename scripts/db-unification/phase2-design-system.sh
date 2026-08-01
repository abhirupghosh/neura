#!/usr/bin/env bash
# NEURA-703 / ADR-0027 — Phase 2: move the design-system tables into a
# `design_system` schema of the main app DB.
#
# Usage:
#   MAIN_DSN=postgresql://...  DS_DSN=postgresql://...  [APP_ROLE=neura] ./phase2-design-system.sh
#
# Strategy: rename the source DB's `public` schema to `design_system`
# IN PLACE, then dump that schema and restore it into the main DB. The
# rename means pg_dump emits fully-qualified `design_system.*` DDL — no
# fragile sed rewriting. The old DB is retired after this phase.
#
# REQUIRES the NEURA-703 code deploy (search_path on the design_system pool)
# to be LIVE before running — the old pool code cannot see the new schema.
#
# pg_dump/pg_restore client major version must be >= the server's
# (Railway prod runs PG 18). The gate below enforces it.
#
# NOT idempotent — one-shot data move. On failure the dump archive is
# PRESERVED (path printed) and the source DB keeps the renamed schema;
# rollback: on MAIN_DSN `DROP SCHEMA IF EXISTS design_system CASCADE`,
# on DS_DSN `DROP SCHEMA public; ALTER SCHEMA design_system RENAME TO public;`
set -euo pipefail

: "${MAIN_DSN:?set MAIN_DSN}"
: "${DS_DSN:?set DS_DSN}"

q() { psql "$1" -X -A -t -v ON_ERROR_STOP=1 -c "$2"; }
fail() { echo "ABORT: $*" >&2; exit 1; }

WORK="${WORK_DIR:-$(mktemp -d)}"
mkdir -p "$WORK"
KEEP_ARTIFACT=1
cleanup() {
  if [ "$KEEP_ARTIFACT" = "1" ] && [ -f "$WORK/design_system.dump" ]; then
    echo "NOTE: dump archive preserved for inspection/retry: $WORK/design_system.dump" >&2
  else
    rm -rf "$WORK"
  fi
}
trap cleanup EXIT

echo "== 0/7 gates =="
# Swapped-DSN protection BEFORE any mutation: renaming `public` on the
# main app DB would be catastrophic.
# RESUME support: if a prior run already renamed the source schema (the
# rename commits even when the restore rolls back), pick up from the dump.
RESUME=0
if q "$DS_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='design_system' AND table_name='components'" | grep -q 1; then
  echo "-- source schema already renamed by a prior run: RESUME mode (skipping step 1)"
  RESUME=1
else
  q "$DS_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='components'" \
    | grep -q 1 || fail "DS_DSN does not look like the design-system DB (no public.components)"
fi
q "$DS_DSN" "SELECT CASE WHEN EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='users') THEN 1 ELSE 0 END" \
  | grep -q '^0$' || fail "DS_DSN has public.users — this looks like the MAIN app DB. Swapped DSNs?"
q "$MAIN_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='users'" \
  | grep -q 1 || fail "MAIN_DSN does not look like the main app DB (no public.users)"
[ "$(q "$MAIN_DSN" "SELECT count(*) FROM pg_namespace WHERE nspname='design_system'")" = "0" ] \
  || fail "design_system schema already exists in the main DB (partial prior run? clean up first)"

SERVER_MAJOR=$(q "$MAIN_DSN" "SHOW server_version" | cut -d. -f1)
CLIENT_MAJOR=$(pg_dump --version | grep -oE '[0-9]+' | head -1)
[ "$CLIENT_MAJOR" -ge "$SERVER_MAJOR" ] \
  || fail "pg_dump client v$CLIENT_MAJOR < server v$SERVER_MAJOR — install postgresql-client-$SERVER_MAJOR"

echo "-- extension inventory in DS public:"
EXTS=$(q "$DS_DSN" "SELECT COALESCE(string_agg(e.extname, ','), '') FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE n.nspname='public'")
echo "   ${EXTS:-<none>}"
# Known relocatable extensions get shuffled around the rename in step 1
# (see there). Anything else is an unreviewed hazard: its objects would
# ride the schema rename but pg_dump does not emit extension members, so
# the restore would reference types/functions that don't exist.
RELOCATE_EXTS=""
for e in ${EXTS//,/ }; do
  case "$e" in
    plpgsql) : ;;                       # pg_catalog-backed, unaffected
    pgcrypto|vector) RELOCATE_EXTS="$RELOCATE_EXTS $e" ;;
    *) [ "${FORCE_EXTENSIONS:-0}" = "1" ] \
         || fail "unreviewed extension in DS public: $e — audit it, then re-run with FORCE_EXTENSIONS=1" ;;
  esac
done
# Every relocatable extension used by DS tables must exist in the main DB
# (dumped column types/opclasses will reference public.<type> there).
for e in $RELOCATE_EXTS; do
  q "$MAIN_DSN" "SELECT 1 FROM pg_extension WHERE extname='$e'" | grep -q 1 \
    || fail "extension '$e' is used by the DS DB but not installed in the main DB — CREATE EXTENSION $e there first"
done

echo "-- functions whose bodies reference 'public.' explicitly (will NOT be rewritten by the rename):"
q "$DS_DSN" "SELECT COALESCE(string_agg(p.proname, ', '), '<none>') FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.prosrc LIKE '%public.%'"
echo "   ^ if any listed, audit them: post-restore those references resolve to the MAIN app's public schema."

echo "== 1/7 rename public -> design_system in the source DB (extension shuffle) =="
if [ "$RESUME" = "1" ]; then
  echo "  (skipped — already renamed)"
else
# Relocatable extensions (vector, pgcrypto) must NOT ride the rename:
# park them in a holding schema, rename public, then land them in the NEW
# public. pg_dump then emits their types/opclasses as public.* — which
# resolves against the main DB's own extensions on restore. Table columns
# keep working throughout (type OIDs don't change on SET SCHEMA).
psql "$DS_DSN" -X -v ON_ERROR_STOP=1 <<SQL
CREATE SCHEMA IF NOT EXISTS ext_hold;
$(for e in $RELOCATE_EXTS; do echo "ALTER EXTENSION $e SET SCHEMA ext_hold;"; done)
ALTER SCHEMA public RENAME TO design_system;
CREATE SCHEMA public;
$(for e in $RELOCATE_EXTS; do echo "ALTER EXTENSION $e SET SCHEMA public;"; done)
DROP SCHEMA ext_hold;
SQL
fi

echo "== 2/7 dump the design_system schema =="
pg_dump "$DS_DSN" \
  --schema=design_system \
  --no-owner --no-privileges \
  --format=custom \
  --file="$WORK/design_system.dump"
echo "  dumped: $(du -h "$WORK/design_system.dump" | cut -f1)"

echo "== 3/7 restore into the main DB (single transaction — all or nothing) =="
# Exclude MATERIALIZED VIEW DATA from the restore: pg_restore runs with an
# empty search_path, so matview refreshes that call plpgsql helpers with
# unqualified table references (section_tree_jsonb) fail inside the
# restore. Step 4/7 refreshes them explicitly under a correct search_path.
pg_restore -l "$WORK/design_system.dump" | grep -v "MATERIALIZED VIEW DATA" > "$WORK/toc.filtered"
pg_restore \
  --dbname="$MAIN_DSN" \
  --no-owner --no-privileges \
  --single-transaction \
  --exit-on-error \
  --use-list="$WORK/toc.filtered" \
  "$WORK/design_system.dump"

echo "== 3.5/7 repin function-level search_path =="
# Functions restored with a proconfig pin like `search_path=public, pg_temp`
# (a security pin from their original migration) would resolve `public` to
# the MAIN app schema here — REFRESH then fails or, worse, reads the wrong
# tables. Repin every design_system function that names public but not
# design_system. (Bit us live: section_tree_jsonb, 2026-08-01.)
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
DO $$
DECLARE f RECORD;
BEGIN
    FOR f IN
        SELECT p.oid::regprocedure AS sig
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'design_system'
          AND EXISTS (
            SELECT 1 FROM unnest(p.proconfig) cfg
            WHERE cfg LIKE 'search_path=%'
              AND cfg NOT LIKE '%design_system%'
          )
    LOOP
        EXECUTE format('ALTER FUNCTION %s SET search_path = design_system, pg_temp', f.sig);
        RAISE NOTICE 'repinned search_path on %', f.sig;
    END LOOP;
END
$$;
SQL

echo "== 4/7 refresh materialized views =="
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

echo "== 5/7 roles: app writer + external readers =="
# APP_ROLE = the role neura-api's DESIGN_SYSTEM_DATABASE_URL will use. The
# MCP surface writes (create_*, seed_block_graph, set_block_code) and
# refresh_views needs matview OWNERSHIP. Defaults to the restoring role.
APP_ROLE="${APP_ROLE:-$(q "$MAIN_DSN" "SELECT current_user")}"
echo "-- app writer role: $APP_ROLE"
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 -v app_role="$APP_ROLE" <<'SQL'
GRANT USAGE ON SCHEMA design_system TO :"app_role";
GRANT ALL ON ALL TABLES IN SCHEMA design_system TO :"app_role";
GRANT ALL ON ALL SEQUENCES IN SCHEMA design_system TO :"app_role";
SQL
# REFRESH MATERIALIZED VIEW requires ownership — hand the matviews to the
# app role (shell loop: psql -v vars don't interpolate inside DO bodies).
for mv in $(q "$MAIN_DSN" "SELECT matviewname FROM pg_matviews WHERE schemaname='design_system'"); do
  q "$MAIN_DSN" "ALTER MATERIALIZED VIEW design_system.\"$mv\" OWNER TO \"$APP_ROLE\"" >/dev/null
done
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 -v app_role="$APP_ROLE" <<'SQL'
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'design_system_reader') THEN
        GRANT USAGE ON SCHEMA design_system TO design_system_reader;
        GRANT SELECT ON ALL TABLES IN SCHEMA design_system TO design_system_reader;
        -- Future tables come from Alembic; tie the default to the role that
        -- actually creates them (the current/restoring role).
        ALTER DEFAULT PRIVILEGES IN SCHEMA design_system
            GRANT SELECT ON TABLES TO design_system_reader;
        EXECUTE format(
            'ALTER ROLE design_system_reader IN DATABASE %I SET search_path = design_system, public',
            current_database());
        RAISE NOTICE 'design_system_reader scoped to design_system schema';
    ELSE
        RAISE NOTICE 'role design_system_reader not found — create + grant manually';
    END IF;
END
$$;
SQL

echo "== 6/7 verify =="
CMP=$(q "$MAIN_DSN" "SELECT count(*) FROM design_system.components")
SRC=$(q "$DS_DSN" "SELECT count(*) FROM design_system.components")
echo "  components: source=$SRC dest=$CMP"
[ "$CMP" = "$SRC" ] || fail "components count mismatch"
MVS=$(q "$MAIN_DSN" "SELECT count(*) FROM pg_matviews WHERE schemaname='design_system'")
echo "  matviews in dest: $MVS"
[ "$MVS" != "0" ] || fail "no materialized views restored"

KEEP_ARTIFACT=0
echo "== 7/7 done =="
cat <<'NEXT'

Phase 2 data move complete. Now:
  1. Repoint DESIGN_SYSTEM_DATABASE_URL (Infisical prod value AND the
     Railway service variable, set WITHOUT --skip-deploys) at the main DB.
     Use the internal railway host with the APP writer role for neura-api;
     hand design_system_reader DSNs only to dss build / token sync.
  2. After deploy: GET /api/design-system/components?include_drafts=true,
     one MCP write (refresh_views), a dss build:screens run, and
     frontend/scripts/sync-design-tokens.ts.
  3. DELTA CHECK before dropping anything: any design-system MCP write that
     landed between the dump (step 2/7) and the repoint is stranded in the
     old DB's design_system schema. Compare updated_at maxima across
     components/sections/screens/prototypes and re-copy stragglers.
  4. After a soak (>=1 week), drop the old database from the Railway
     Postgres service:  DROP DATABASE design_system;
NEXT
