#!/usr/bin/env bash
# NEURA-703 / ADR-0027 — Phase 1: move the agent_workbench legacy-table DATA
# into the main app DB and populate the 044 consolidated tables.
#
# Usage:
#   MAIN_DSN=postgresql://...  DS_DSN=postgresql://...  ./phase1-workbench.sh
#
# DATA-ONLY by design (adversarial review findings 1-2, and how the real
# prod cutover was executed on 2026-07-31): Alembic 065 owns ALL DDL — the
# schema, the legacy tables, indexes, and triggers already exist in the
# main DB before this script runs. A schema-level pg_dump/pg_restore can
# never succeed against that state (CREATE SCHEMA/TABLE collisions), and
# psql \copy also sidesteps client/server version-mismatch failures that
# block pg_dump entirely (prod runs PG 18; most workstations ship 16).
#
# One-shot: the destination legacy tables must be EMPTY. The script aborts
# before copying anything if they are not (re-run after cleaning up, or
# accept the prior copy). The backfill step alone is safely re-runnable.
set -euo pipefail

: "${MAIN_DSN:?set MAIN_DSN}"
: "${DS_DSN:?set DS_DSN}"

q() { psql "$1" -X -A -t -v ON_ERROR_STOP=1 -c "$2"; }
fail() { echo "ABORT: $*" >&2; exit 1; }

echo "== 0/5 gates =="
[ "$(q "$MAIN_DSN" "SELECT current_database()")" != "$(q "$DS_DSN" "SELECT current_database()")" ] \
  || fail "MAIN_DSN and DS_DSN point at the same database"
q "$MAIN_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='users'" \
  | grep -q 1 || fail "MAIN_DSN does not look like the main app DB (no public.users) — swapped DSNs?"
for t in pr_link pr_evidence agent_learning learning link; do
  q "$MAIN_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='agent_workbench' AND table_name='$t'" \
    | grep -q 1 || fail "main DB is missing agent_workbench.$t — run 'alembic upgrade head' (065) first"
done
for t in pr_link pr_evidence agent_learning; do
  q "$DS_DSN" "SELECT 1 FROM information_schema.tables WHERE table_schema='agent_workbench' AND table_name='$t'" \
    | grep -q 1 || fail "source DB is missing agent_workbench.$t — nothing to move?"
  dst=$(q "$MAIN_DSN" "SELECT count(*) FROM agent_workbench.$t")
  [ "$dst" = "0" ] || fail "main DB agent_workbench.$t already has $dst rows — one-shot copy refuses to run twice"
done

echo "== 1/5 copy legacy rows (psql \\copy, explicit columns, generated cols excluded) =="
copy_table() { # table columns
  psql "$DS_DSN" -X -v ON_ERROR_STOP=1 -c "\copy (SELECT $2 FROM agent_workbench.$1) TO STDOUT WITH (FORMAT csv)" \
  | psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 -c "\copy agent_workbench.$1 ($2) FROM STDIN WITH (FORMAT csv)"
}
copy_table pr_link "id, repo, pr_number, linear_ticket_id, title, branch, base_branch, pr_url, pr_state, metadata, created_by, created_at, updated_at"
copy_table pr_evidence "id, repo, pr_number, agent_id, kind, title, description, filename, content_type, size_bytes, checksum_sha256, r2_key, public_url, tags, metadata, created_by, created_at"
copy_table agent_learning "id, repo, pr_number, agent_id, kind, title, content, tags, severity, related_evidence_ids, metadata, created_by, created_at, updated_at"

echo "== 2/5 divergence report (legacy rows that would be silently skipped) =="
# ON CONFLICT DO NOTHING in the backfill drops a legacy pr_link row when a
# consolidated `link` row already exists for the same (repo, pr_number).
# Surface those rows so the operator decides instead of losing data silently.
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
SELECT 'DIVERGENT pr_link vs link: ' || p.repo || '#' || p.pr_number
       || ' legacy_ticket=' || COALESCE(p.linear_ticket_id, '<null>')
       || ' link_ticket='   || l.linear_issue_id
FROM agent_workbench.pr_link p
JOIN agent_workbench.link  l
  ON l.repo = p.repo AND l.pr_number = p.pr_number
WHERE p.linear_ticket_id IS DISTINCT FROM l.linear_issue_id;
SQL
echo "  (no output above = no divergence)"

echo "== 3/5 idempotent backfill into learning/link (identical to Alembic 065) =="
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
    INSERT INTO agent_workbench.learning (
        id, linear_issue_id, repo, pr_number, agent_id, kind, severity,
        title, body, tags, related_evidence_ids, metadata, created_by,
        created_at, updated_at
    )
    SELECT id, NULL::text, repo, pr_number, agent_id, kind,
           COALESCE(severity, 'info'), title, content, tags,
           related_evidence_ids, metadata, created_by, created_at, updated_at
    FROM agent_workbench.agent_learning
    ON CONFLICT (id) DO NOTHING;
END
$$;

DO $$
DECLARE
    skipped_rows BIGINT := 0;
BEGIN
    SELECT COUNT(*) INTO skipped_rows
      FROM agent_workbench.pr_link
     WHERE linear_ticket_id IS NULL;
    IF skipped_rows > 0 THEN
        RAISE NOTICE 'phase1: skipping % pr_link rows with no ticket', skipped_rows;
    END IF;
    INSERT INTO agent_workbench.link (
        id, linear_issue_id, repo, pr_number, title, branch, base_branch,
        pr_url, pr_state, metadata, created_by, created_at, updated_at
    )
    SELECT id, linear_ticket_id, repo, pr_number, title, branch,
           COALESCE(base_branch, 'main'), pr_url, pr_state, metadata,
           created_by, created_at, updated_at
    FROM agent_workbench.pr_link
    WHERE linear_ticket_id IS NOT NULL
    ON CONFLICT DO NOTHING;
END
$$;
SQL

echo "== 4/5 verify row counts (source must equal dest for the 3 legacy tables) =="
mismatch=0
for t in pr_link pr_evidence agent_learning; do
  src=$(q "$DS_DSN" "SELECT count(*) FROM agent_workbench.$t")
  dst=$(q "$MAIN_DSN" "SELECT count(*) FROM agent_workbench.$t")
  echo "  agent_workbench.$t  source=$src  dest=$dst"
  [ "$src" = "$dst" ] || mismatch=1
done
for t in learning link; do
  echo "  agent_workbench.$t  dest=$(q "$MAIN_DSN" "SELECT count(*) FROM agent_workbench.$t")"
done
[ "$mismatch" = "0" ] || fail "row-count mismatch between source and destination"

echo "== 5/5 done =="
cat <<'NEXT'

Phase 1 data move complete. Now:
  1. infisical secrets set --env=prod AGENT_WORKBENCH_DATABASE_URL=<main DB DSN, postgresql://,
     internal railway host + scoped app role — NOT the public proxy / superuser DSN>
     AND set the same variable on the neura-api Railway service (Railway
     service variables are the runtime env source; set WITHOUT --skip-deploys).
  2. Wait for the deploy, then run verify-workbench.sh (needs NEURA_BEARER).
  3. DELTA CHECK before any destructive step — writes that landed in the old
     DB after the copy are stranded there. Compare max(created_at) per table:
       psql "$DS_DSN"   -c 'SELECT max(created_at) FROM agent_workbench.pr_evidence'
       psql "$MAIN_DSN" -c 'SELECT max(created_at) FROM agent_workbench.pr_evidence'
     Re-copy any stragglers before proceeding.
  4. Only after verification + delta check, retire the old schema:
       psql "$DS_DSN" -c 'DROP SCHEMA agent_workbench CASCADE'
NEXT
