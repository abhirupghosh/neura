---
doc_id: decisions.0013-postgres-cutover-from-mysql
title: 0013. Postgres Cutover (from MySQL)
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Neura migrated from MySQL to Postgres in Q1 2026 to unlock Row-Level
  Security for tenant isolation, pgvector for embeddings, and native JSONB for design-system
  block trees. The cutover ran in PRs 66 through 69 with a dual-engine compatibility
  layer that has since aged out; production is Postgres-only.
machine_summary: Postgres cutover landed via PRs 66 through 69 with hardening in 72.
  Drivers — RLS for tenant isolation (ADR-0005), pgvector for chat/agent embeddings,
  JSONB for design-system block trees, asyncpg's first-class async story. Compat layer
  (sql_dialect.py, _dialects.py) supported MySQL-style fallbacks during cutover; deprecated.
  AsyncPG DatabasePool, Alembic with SSL handling, Better Auth migration off Drizzle-MySQL.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- postgres-cutover
- database
- railway
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by:
  - architecture.postgres-cutover
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0005-postgres-with-rls-for-multitenancy
disclosure_group: decisions
source_paths:
  md: docs/decisions/0013-postgres-cutover-from-mysql.md
  html: docs/decisions/0013-postgres-cutover-from-mysql.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — backfill for the MySQL → Postgres cutover that landed
    in PRs 66 through 69 with hardening in 72; rationale, dual-engine compat (since
    deprecated), pgvector and JSONB drivers.
  content_changed: true
  reviewers: []
  related_pr: null
order: 130
summary: Architecture decision — Neura runs on Postgres (cutover from MySQL in Q1
  2026) to unlock RLS, pgvector, and JSONB.
---

# 0013. Postgres Cutover (from MySQL)

> **Companion HTML:** [0013-postgres-cutover-from-mysql.html](0013-postgres-cutover-from-mysql.html)

- Status: accepted
- Decision date: 2026-Q1 (cutover PRs #66–#69; hardening #72)
- Deciders: @abhirup
- Historical ticket: none (predates ticket tracking)
- Shipped surface: `src/neura/config.py`, `src/neura/db/`, all Alembic migrations after #70
- Companion docs: [`docs/architecture/postgres-cutover.md`][cutover-doc], [`docs/projects/001-postgres-cutover/spec.md`][cutover-project]

## Context

Neura v0 ran on MySQL via SQLAlchemy. Three forcing pressures emerged simultaneously in Q1 2026:

1. **Multi-tenant isolation.** The path to safe multi-tenancy required Row-Level Security ([ADR-0005](0005-postgres-with-rls-for-multitenancy.md)). MySQL has no RLS; application-level predicate enforcement was the failure mode we were trying to eliminate.
2. **Embeddings.** Chat memory, repo memory, and the agent skill index all needed vector similarity search. MySQL has no first-class vector type; bolt-on extensions were fragile and slow at our needed dimensionality (384). Postgres has `pgvector`, which is production-grade and the de-facto industry standard.
3. **Design-system schema flexibility.** The design-system block graph needs nested JSON for component children and prop maps. MySQL's JSON type predates Postgres's JSONB; index support and operator coverage are weaker. Postgres JSONB + GIN indexes match the access patterns the design-system v2 plan needs.

Auth-server's Drizzle dialect was also Postgres-native; running it against MySQL required patches that were a chore to maintain.

The cutover was disruptive but bounded: ~30 migrations to port, asyncpg to wire in, RLS to add, Better Auth to point at Postgres. The dual-engine compat layer let us land the change incrementally without breaking dev environments mid-stream.

## Decision

Migrate Neura from MySQL to Postgres in Q1 2026. The migration was executed in PRs #66, #67, #68, #69, with hardening + review fixes in #72. Production runs Postgres only as of #72; the MySQL compat code path is deprecated.

### §1 — Postgres-only settings

[`src/neura/config.py`][config] surfaces Postgres-specific settings (DATABASE_URL, POSTGRES_HOST, POSTGRES_USER, …). MySQL env vars are no longer read in production code paths; the Settings model coerces them away.

### §2 — asyncpg `DatabasePool` is the canonical connection layer

`src/neura/db/connection.py` exposes `DatabasePool`, an asyncpg pool wrapper. SQLAlchemy ORM is no longer the primary access pattern; repositories use raw asyncpg via the pool with hand-shaped queries. ORM is retained for migrations (Alembic) and the few legacy code paths that haven't been ported.

### §3 — Alembic with SSL handling for Railway

Railway-hosted Postgres requires SSL by default. Alembic's `env.py` injects `ssl=require` into the asyncpg connection string when running against the production DB and falls back to `ssl=prefer` for local Docker (where SSL is unavailable). Migration ordering is preserved from MySQL — the `001_initial_schema.py` … `030_meeting_user_preferences.py` chain is the same, with Postgres-flavored DDL.

### §4 — pgvector enabled at migration time

The first Postgres-only migration enables the `vector` extension and adds `embedding vector(384)` columns to memory tables. The embedding generator (`all-minilm` 384-d via Ollama) was sized to match this column type.

### §5 — RLS on tenant-scoped tables

Every tenant-scoped table gains the four-line RLS block (column + ENABLE + FORCE + policy) per [ADR-0005](0005-postgres-with-rls-for-multitenancy.md). Migration #029 (`org_brain_rls.py`) is the canonical example.

### §6 — Compat layer is deprecated, not removed

`src/neura/db/sql_dialect.py` and `src/neura/db/_dialects.py` exist to bridge SQL idiom differences (UPSERT, JSON path, generated columns) during the cutover. As of #72 every production path uses Postgres idioms; the compat layer is dead code retained for one release in case rollback was needed. Its removal is a follow-up.

### §7 — Better Auth migrated off Drizzle-MySQL

`auth-server/`'s Drizzle config switched from `mysql2` to `node-postgres`. Better Auth's session and user tables run on Postgres natively; the migration was largely a config flip plus a one-shot data move.

## Consequences

### Positive

- RLS makes tenant isolation a DB-engine property, not an application property ([ADR-0005](0005-postgres-with-rls-for-multitenancy.md)).
- pgvector unlocks production-quality semantic search across chat memory and skill index without third-party vector DB dependency.
- JSONB + GIN indexes support the design-system v2 schema cleanly (ADR-0010 nested sections).
- asyncpg is meaningfully faster than `aiomysql` for our access patterns (rough measurement: 30–50% lower p99 on hot read paths).
- Better Auth Postgres support is first-class — no more dialect-specific patches.

### Negative

- The cutover invalidated the existing MySQL operational playbook; ops runbooks needed rewriting (tracked under [`docs/projects/001-postgres-cutover/spec.md`][cutover-project] and [`docs/runbooks/railway-postgres-cutover.md`][railway-runbook]).
- Some queries that were idiomatic in MySQL (e.g., `INSERT … ON DUPLICATE KEY UPDATE`) had to be ported to `INSERT … ON CONFLICT DO UPDATE`. The compat shim handled the bulk; one or two were missed and caught in #72 review.
- Developer machines now need Postgres locally. `docker-compose.yml` ships a Postgres service; the one-time setup friction is real for new contributors.
- pg_dump is the only reasonable backup story; `mysqldump`-shaped retrospective tooling is gone.

### Neutral

- The MySQL compat code lingers as dead code; removing it is a 30-minute follow-up but not blocking.
- Some legacy ORM-mode repositories haven't been ported to raw asyncpg. They work, but the two access patterns coexist; long-term we want one canonical pattern.

## Alternatives considered

1. **Stay on MySQL + bolt-on vector search.** Considered. Vector search via `mysql_vector` (third-party) was tested; performance at 384-d was 5–10x worse than pgvector and the extension's stability story was thin. Rejected.
2. **Stay on MySQL + application-level RLS.** Rejected for the security-vs-liveness reasoning in [ADR-0005](0005-postgres-with-rls-for-multitenancy.md). Application-level enforcement is the failure mode the cutover exists to eliminate.
3. **Cutover to CockroachDB or YugabyteDB.** Considered briefly. Rejected — distributed-SQL value is realized at much larger scale than v1's footprint; the operational complexity premium isn't earned today. Railway-managed Postgres is the right size.

## Implementation outline

1. PRs #66–#69 landed the engine swap: Postgres-only settings, asyncpg pool, Alembic ported, RLS on tenant-scoped tables, pgvector enabled, Better Auth on `node-postgres`.
2. PR #72 captured review feedback: SSL handling for Railway, missing UPSERT shims, tenant_scope active-transaction guard, repository pattern hardening.
3. Companion docs: `docs/architecture/postgres-cutover.md` (current-state design note), `docs/projects/001-postgres-cutover/spec.md` (project spec), `docs/runbooks/railway-postgres-cutover.md` (ops runbook for the cutover itself + ongoing Postgres ops).
4. Future hardening lives in subsequent ADRs (RLS extensions, pgvector tuning, etc.) — this ADR documents the cutover decision itself.

## Open questions

- When to delete the MySQL compat layer (`src/neura/db/sql_dialect.py`, `_dialects.py`). No rollback case has materialized; safe to remove on the next architecture-cleanup PR.
- Whether to formalize the asyncpg-only repository pattern as the canonical one (and migrate the last ORM-mode repositories). Tracked as project 015 candidate.

[cutover-doc]: ../architecture/postgres-cutover.md
[cutover-project]: ../projects/001-postgres-cutover/spec.md
[railway-runbook]: ../runbooks/railway-postgres-cutover.md
[config]: ../../src/neura/config.py
