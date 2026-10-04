---
doc_id: decisions.0027-unify-postgres-databases
title: 0027 — Unify the design-system and agent-workbench Postgres into the main app database
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-07-31'
last_updated: '2026-08-31'
last_reviewed_at: '2026-08-31'
review_due_at: '2027-08-31'
review_cadence: 365d
human_summary: 'One OLTP database: the agent_workbench schema and the design-system tables move into the
  main app DB, Alembic owns every migration for it, and the telemetry TimescaleDB stays separate.'
machine_summary: ADR-0027 (NEURA-703). agent_workbench schema and design-system tables (new design_system
  schema resolved via search_path) move into the DATABASE_URL database; raw-SQL migrations/*.sql and the
  workbench runner are frozen and Alembic owns all main-DB DDL; no fallback DSN resolution; telemetry
  TimescaleDB unchanged per ADR-0023.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- database
- design-system
- agent-workbench
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by:
  - runbooks.db-unification-cutover
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0023-telemetry-analytics-substrate
disclosure_group: overview
source_paths:
  md: docs/decisions/0027-unify-postgres-databases.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-07-31'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# 0027 — Unify the design-system and agent-workbench Postgres into the main app database

- Status: accepted
- Date: 2026-07-31
- Historical ticket: NEURA-703
- Deciders: Abhirup Ghosh

## Context and Problem Statement

Neura's OLTP state is split across two logical databases on the **same** Railway
Postgres instance:

| Database | Selected by | Holds |
|---|---|---|
| main app DB | `DATABASE_URL` | all app tables (`public`), `agent_orchestrator` schema, and — since Alembic `044` — the consolidated `agent_workbench.learning` / `agent_workbench.link` tables |
| `design_system` DB | `DESIGN_SYSTEM_DATABASE_URL` | design-system tables (unqualified, in that DB's `public` schema) **and**, accidentally, the legacy `agent_workbench` schema (`pr_link`, `pr_evidence`, `agent_learning`) |

Three migration systems write to them: Alembic (`src/neura/db/migrations/`,
main DB), raw SQL (`migrations/*.sql`, design-system DB), and a bespoke runner
(`src/neura/agent_workbench/migrations/runner.py`, wherever the workbench pool
points). DB ownership per system is convention, not code.

This produced a production split-brain: `044_workbench_consolidation` created
`agent_workbench.learning`/`link` in the main DB, while the workbench MCP pool —
`AGENT_WORKBENCH_DATABASE_URL` unset — silently fell back to the design-system
DB (`agent_workbench/config.py`). The consolidated `/mcp/agent-workbench`
tools `record_learning`, `search_learnings`, and `get_context` therefore hit
nonexistent tables and returned `internal_error` on **every call** from
~2026-07-13 onward. 044's `IF EXISTS`-guarded backfills masked the failure:
run against the wrong DB they skipped everything and reported success.

## Decision

1. **One OLTP database.** The `agent_workbench` schema and the design-system
   tables move into the main app DB. The design-system tables land in a new
   `design_system` schema (they are currently unqualified in their own DB's
   `public` schema; `search_path` makes the move transparent to all SQL).
2. **The telemetry TimescaleDB stays separate** (ADR-0023). It is a different
   engine with a different workload; nothing here changes it.
3. **Alembic owns all migrations going forward.** The raw-SQL tree
   (`migrations/*.sql`) and the bespoke workbench runner are frozen at their
   current high-water marks. Future DDL for any schema in the main DB —
   `public`, `agent_workbench`, `agent_orchestrator`, `design_system` — ships
   as an Alembic revision (raw `op.execute` SQL is fine; the tool is the point,
   not the style).
4. **No fallback DSN resolution.** Module pools resolve an explicit override
   env var and then `DATABASE_URL` — never a *different subsystem's* DSN.
   `agent_workbench/config.py` drops its `DESIGN_SYSTEM_DATABASE_URL` fallback
   and mirrors `agent_orchestrator/pool.py` (override → `DATABASE_URL`, with
   `+asyncpg` scheme coercion).
5. **`DESIGN_SYSTEM_DATABASE_URL` survives as a variable** (it is referenced
   across three repos), but after cutover its *value* points at the main DB.
   External consumers (dss build, token sync) keep working via a role-level
   `ALTER ROLE … SET search_path = design_system, public`.

## Consequences

**Positive**

- The workbench MCP outage class is structurally impossible: every Alembic
  migration and every pool target the same database.
- One backup/restore story, one connection surface, one migration history.
- The `design_system_reader` role gets *narrower*: scoped to the
  `design_system` schema in the main DB, it can no longer see a whole
  database of unrelated tables.

**Negative / accepted risks**

- Single blast radius: a bad main-DB incident now takes the design-system
  surface with it. Accepted — they already share the physical instance, so
  isolation was nominal.
- Connection budget: the per-module pools (design_system 2–10, workbench 2–10,
  orchestrator 2–10, main app pool) now all target one database. Verified
  against the instance's `max_connections` in the cutover preflight.
- dss build-time matview scans share the DB with OLTP. Same instance before
  and after; no measured change expected.
- `search_path`-based resolution is inherently weaker than schema-qualified
  SQL: `pg_temp` is implicitly searched first for relations, and a missing
  design-system relation falls through to the app's `public` schema. The
  table sets don't collide today; the long-term fix is schema-qualifying the
  design-system SQL and dropping `public` from the path, tracked as
  follow-up work on NEURA-703.

## Cutover

Two phases, no write freeze (the affected workbench tools were hard-down
already; reads are re-verified after each step). Scripts:
`scripts/db-unification/`; runbook: `docs/runbooks/db-unification-cutover.md`.

- **Phase 1 (workbench):** Alembic `065` first (owns all DDL: legacy tables +
  idempotent 044 backfills) → **data-only** copy of the legacy rows via
  `psql \copy` (a schema-level dump/restore cannot succeed against a DB that
  has run 044/065, and `\copy` is immune to pg_dump client/server version
  mismatches) → set `AGENT_WORKBENCH_DATABASE_URL` (Infisical + the Railway
  service variable) → deploy → verify `record_learning` / `search_learnings` /
  `get_context` / `list_evidence` → delta-check stragglers before dropping the
  old schema. Executed against prod 2026-07-31.
- **Phase 2 (design system):** dump the design-system DB's `public` schema →
  restore as `design_system` schema in the main DB → rebuild matviews →
  `ALTER ROLE` search_path for reader roles → repoint
  `DESIGN_SYSTEM_DATABASE_URL` → deploy → verify `/api/design-system/*`, the
  design-system MCP, dss `build:screens`, and `sync-design-tokens.ts` → after
  soak, drop the old `design_system` database.

## Alternatives considered

- **Patch in place** (create `learning`/`link` in the design-system DB via the
  bespoke runner): smallest diff, but cements the accidental tenancy and keeps
  three migration systems aimed at two databases on convention alone.
- **Separate database per subsystem with hard config validation**: honest
  isolation, but multiplies operational surface for subsystems that already
  share an instance, and none of the workloads justify it.
