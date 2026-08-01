---
title: DB unification cutover (NEURA-703)
status: active
owner: platform
adr: docs/decisions/0027-unify-postgres-databases.md
---

# DB unification cutover — design_system + agent_workbench → main app DB

Executes [ADR-0027](../decisions/0027-unify-postgres-databases.md). Two
phases, independently shippable. Scripts live in `scripts/db-unification/`.

**Write-window caveat (adversarial review, 2026-08-01).** "No write freeze"
is only fully true for the consolidated learning tools (hard-down until
phase 1). The legacy `/mcp/pr-evidence` + `/mcp/agent-memory` servers and
the design-system MCP **keep writing to the old DB** between each phase's
copy step and the DSN repoint + redeploy — a window of minutes, not
seconds. Every phase therefore ends with a mandatory **delta check**
(compare `max(created_at)`/`max(updated_at)` per table, re-copy
stragglers) before any destructive step, and nothing is dropped until it
passes. For guaranteed-zero-loss, briefly stop `neura-api` (or run phase 2
in a low-traffic window) instead.

## Prerequisites

- The NEURA-703 code PR is **merged and deployed** (pool fallback removal +
  Alembic 065 + search_path support). Alembic 065 must have run
  (`infisical run -- uv run alembic upgrade head`).
- Shell with `psql`/`pg_dump`/`pg_restore` ≥ the server major version and
  network reach to the Railway Postgres. Either:
  - `railway run --service <Postgres-linked svc> bash` (private domain), or
  - public-proxy DSNs from the Railway dashboard.
- Two DSNs exported, plain `postgresql://` scheme:
  - `MAIN_DSN` — the main app database (same DB `DATABASE_URL` points at).
  - `DS_DSN` — the standalone `design_system` database.
- `NEURA_BEARER` (per-user token) for verification probes.

## Phase 0 — preflight

```bash
MAIN_DSN=... DS_DSN=... scripts/db-unification/preflight.sh
```

Confirm: both DSNs on the same `system_identifier`; connection headroom
(sum of pool maxima ≈ main 10 + workbench 10 + orchestrator 10 +
design-system 10 + external build clients, must clear `max_connections`
with margin); `agent_workbench.learning`/`link` present in the main DB;
`design_system` schema absent from the main DB.

## Phase 1 — agent_workbench

> Executed against prod on 2026-07-31 (see NEURA-703 execution log). The
> script is **data-only** (`psql \copy`): Alembic 065 owns all DDL, so a
> schema-level `pg_dump | pg_restore` cannot work against a main DB that
> has run 044/065, and `\copy` also sidesteps pg_dump client/server
> version mismatches.

```bash
MAIN_DSN=... DS_DSN=... scripts/db-unification/phase1-workbench.sh
# Set the secret in BOTH places — Infisical is the source of truth, but
# the Railway service variable is what the runtime actually reads. Use the
# internal railway host + the scoped app role, NOT the public proxy /
# superuser DSN you used for the scripts:
infisical secrets set --env=prod AGENT_WORKBENCH_DATABASE_URL=<internal app DSN>
railway variables --service neura-api --set 'AGENT_WORKBENCH_DATABASE_URL=...'
#   (WITHOUT --skip-deploys: a later `railway redeploy` reuses the OLD env
#    snapshot and will not pick the variable up.)
# after the deploy:
NEURA_BEARER=... scripts/db-unification/verify-workbench.sh
```

All probes assert on the JSON-RPC result shape and finish with a
write→read round trip. The `record_learning` probe writes one tagged row
(`neura-703,cutover-probe`) — delete it afterwards if you care. Then run
the **delta check** printed by the script (stragglers written to the old
DB between copy and repoint), and only after both pass:

```bash
psql "$DS_DSN" -c 'DROP SCHEMA agent_workbench CASCADE'
```

**Rollback:** unset `AGENT_WORKBENCH_DATABASE_URL` *and revert the code
deploy* (the new code falls back to `DATABASE_URL`, not the old DB). Data
copied into the main DB is additive; nothing in the old DB was touched
before the final DROP.

## Phase 2 — design system

```bash
MAIN_DSN=... DS_DSN=... APP_ROLE=<neura-api's DB role> scripts/db-unification/phase2-design-system.sh
# Same both-places rule as phase 1; the app DSN must use the WRITER role
# (the MCP surface writes and refresh_views needs matview ownership) —
# design_system_reader is only for dss build / token sync:
infisical secrets set --env=prod DESIGN_SYSTEM_DATABASE_URL=<internal app-writer DSN>
railway variables --service neura-api --set 'DESIGN_SYSTEM_DATABASE_URL=...'  # no --skip-deploys
```

Verify, in order:

1. `GET /api/design-system/components?include_drafts=true` returns rows.
2. Design-system MCP: `search_components`, one write (`refresh_views`).
3. dss repo: `DATABASE_URL=<new value> bun run build:screens` completes.
4. `frontend/scripts/sync-design-tokens.ts` emits non-stub tokens.
5. e2e specs that hit `DESIGN_SYSTEM_DATABASE_URL` still pass.

Then update the dss repo's CI secret + teammates' root `.env.local`, and
after a soak (suggest ≥1 week) drop the old database from the Railway
Postgres service: `DROP DATABASE design_system;`.

**Rollback (before the old DB is dropped):** repoint
`DESIGN_SYSTEM_DATABASE_URL` back at the old DB and undo its schema
rename: `ALTER SCHEMA design_system RENAME TO public;` (drop the empty
`public` first). The in-place rename in step 1/6 is the only mutation the
script makes on the old DB.

## Aftercare

- `migrations/README.md` and the bespoke workbench runner are frozen —
  new DDL for any main-DB schema ships as Alembic revisions (ADR-0027 §3).
- Delete the two orphan-era rows in `docs`/`CLAUDE.md` if any doc still
  claims the design-system DB is standalone.
- Update GBrain / agent-learnings with the outcome via `/wrap-up`.
