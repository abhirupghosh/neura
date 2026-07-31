#!/usr/bin/env bash
# NEURA-703 / ADR-0027 — Phase 1: move the agent_workbench schema into the
# main app DB and populate the 044 consolidated tables.
#
# Usage:
#   MAIN_DSN=postgresql://...  DS_DSN=postgresql://...  ./phase1-workbench.sh
#
# Idempotent: pg_restore uses --if-exists on nothing (tables are created
# IF NOT EXISTS by Alembic 065; the data copy uses ON CONFLICT-free COPY,
# so re-running against a DB that already holds the rows will fail loudly
# rather than duplicate — that is the desired behavior for a one-shot
# data move). The backfill step IS safely re-runnable.
set -euo pipefail

: "${MAIN_DSN:?set MAIN_DSN}"
: "${DS_DSN:?set DS_DSN}"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

echo "== 1/4 dump agent_workbench schema from the design_system DB =="
pg_dump "$DS_DSN" \
  --schema=agent_workbench \
  --no-owner --no-privileges \
  --format=custom \
  --file="$WORK/agent_workbench.dump"
echo "  dumped: $(du -h "$WORK/agent_workbench.dump" | cut -f1)"

echo "== 2/4 restore into the main DB =="
# 044 already created learning/link (+ their indexes/trigger) in the main
# DB; those tables don't exist in the source dump, so no collision.
# --clean is deliberately NOT used: we never drop main-DB objects.
pg_restore "$MAIN_DSN" \
  --no-owner --no-privileges \
  --exit-on-error \
  "$WORK/agent_workbench.dump"

echo "== 3/4 idempotent backfill into learning/link (mirrors Alembic 065) =="
psql "$MAIN_DSN" -X -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'agent_workbench' AND table_name = 'agent_learning'
    ) THEN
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
    END IF;
END
$$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'agent_workbench' AND table_name = 'pr_link'
    ) THEN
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
    END IF;
END
$$;
SQL

echo "== 4/4 verify row counts =="
for t in pr_link pr_evidence agent_learning learning link; do
  src=$(psql "$DS_DSN" -X -A -t -c "SELECT count(*) FROM agent_workbench.$t" 2>/dev/null || echo "-")
  dst=$(psql "$MAIN_DSN" -X -A -t -c "SELECT count(*) FROM agent_workbench.$t" 2>/dev/null || echo "-")
  echo "  agent_workbench.$t  design_system_db=$src  main_db=$dst"
done

cat <<'NEXT'

Phase 1 data move complete. Now:
  1. infisical secrets set --env=prod AGENT_WORKBENCH_DATABASE_URL=<main DB DSN, postgresql://>
  2. Redeploy / restart neura-api so the workbench + legacy MCP pools reconnect.
  3. Run verify-workbench.sh (needs NEURA_BEARER) — all four probes must pass.
  4. After verification, drop the stale schema from the old DB:
       psql "$DS_DSN" -c 'DROP SCHEMA agent_workbench CASCADE'
NEXT
