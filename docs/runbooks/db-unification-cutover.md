---
title: DB unification cutover (NEURA-703)
status: active
owner: platform
adr: docs/decisions/0027-unify-postgres-databases.md
---

# DB unification cutover — design_system + agent_workbench → main app DB

Executes [ADR-0027](../decisions/0027-unify-postgres-databases.md). Two
phases, independently shippable. Scripts live in `scripts/db-unification/`.
No write freeze required: the workbench learning tools are hard-down until
phase 1 completes (that is the outage being fixed), and the design-system
write surface tolerates the seconds-long phase 2 window.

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

```bash
MAIN_DSN=... DS_DSN=... scripts/db-unification/phase1-workbench.sh
infisical secrets set --env=prod AGENT_WORKBENCH_DATABASE_URL=<MAIN_DSN>
# redeploy neura-api, then:
NEURA_BEARER=... scripts/db-unification/verify-workbench.sh
```

All four probes (`search_learnings`, `get_context`, `list_evidence`,
`record_learning`) must pass. The `record_learning` probe writes one
tagged row (`neura-703,cutover-probe`) — delete it afterwards if you care.
Then retire the stale source schema:

```bash
psql "$DS_DSN" -c 'DROP SCHEMA agent_workbench CASCADE'
```

**Rollback:** unset `AGENT_WORKBENCH_DATABASE_URL` *and revert the code
deploy* (the new code falls back to `DATABASE_URL`, not the old DB). Data
copied into the main DB is additive; nothing in the old DB was touched
before the final DROP.

## Phase 2 — design system

```bash
MAIN_DSN=... DS_DSN=... scripts/db-unification/phase2-design-system.sh
infisical secrets set --env=prod DESIGN_SYSTEM_DATABASE_URL=<MAIN_DSN value>
# redeploy neura-api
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
