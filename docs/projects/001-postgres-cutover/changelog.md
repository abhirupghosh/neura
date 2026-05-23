---
doc_id: projects.001-postgres-cutover.changelog
title: Postgres Cutover Changelog (Phase 0a)
section: projects
type: project
doc_kind: initiative_changelog
status: historical
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Historical changelog for the Phase 0a Postgres cutover stack, updated with the current Postgres-only runtime state and code-grounded correction notes.
machine_summary: Phase 0a Postgres cutover changelog summarizing PRs 66-69, current Postgres-only corrections, config and Alembic changes, repository SQL helpers, org-brain RLS, auth-server pg Pool wiring, tests, and operational follow-up state.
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
- ci
- tenant-isolation
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - design.neura-postgres-cutover
  - architecture.neura-tenant-context-propagation
  - runbook.railway-postgres-cutover
disclosure_group: projects
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - historical PR docs
  - current source code inspection
  - current test inspection
  review_required_fields:
  - human signoff on PR aggregate counts
  - human signoff on production cutover dates
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated from docs/postgres-cutover-changelog.md during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated from docs/postgres-cutover-changelog.md during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated from docs/postgres-cutover-changelog.md during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: codex
  change_type: updated
  summary: Replaced stale generated changelog prose with a historical summary plus current Postgres-only corrections grounded in source and tests.
  content_changed: true
  reviewers: []
  related_pr: null
order: 30
summary: Historical changelog for the Phase 0a Postgres cutover stack, updated with current Postgres-only runtime corrections.
source_paths:
  md: docs/projects/001-postgres-cutover/changelog.md
  html: docs/projects/001-postgres-cutover/changelog.html
---

# Postgres Cutover Changelog (Phase 0a)

This document records the historical Phase 0a Postgres cutover stack and the
current corrections needed when reading those PR-era notes.

Current reader warning: the app runtime is no longer dialect-switchable. The
current code accepts Postgres only for the application database, Alembic, and
auth-server. Any MySQL fallback, rollback, or dual-runtime language below is
historical.

## Current Corrections to Historical PR Notes

| Historical claim | Current state on 2026-05-20 |
|---|---|
| Runtime routes MySQL or Postgres by `DATABASE_DIALECT`. | `Settings` and `DatabasePool` reject MySQL. `DATABASE_DIALECT` may be empty or `postgres` only. |
| Alembic supports MySQL and Postgres. | `src/neura/db/migrations/env.py` rejects MySQL URLs and requires a Postgres asyncpg URL after normalization. |
| `BaseRepository._transaction` still lacks a Postgres path. | It now has an asyncpg transaction adapter and cursor facade. |
| RLS is only future scaffolding. | Migration `029_org_brain_rls` enables and forces RLS on org-brain tenant and personal tables. |
| Auth-server routes MySQL or Postgres. | Auth-server requires a Postgres `DATABASE_URL`, constructs `pg.Pool`, and rejects non-Postgres URLs. |
| Production recovery can use MySQL rollback. | MySQL rollback is not supported. Recovery is Postgres backup, app rollback, or roll-forward fix. |

## Historical PR Stack

| PR | Historical scope | Durable outcome |
|---|---|---|
| PR #66 | Driver, URL, and Alembic config. | Introduced Postgres settings and asyncpg migration path that later became the only supported path. |
| PR #67 | Dialect-aware migrations, pgvector extension, repository audit. | Added migration helpers, `027_pgvector_extension`, local pgvector compose service, repository SQL helpers, and Postgres upsert coverage. |
| PR #68 | Tenant scope, CI Postgres, perf harness, Better Auth dialect work. | Added tenant GUC helpers, middleware request-state contract, Postgres CI coverage, perf comparison harness, and auth-server Postgres preparation. |
| PR #69 | Railway SSL, runbook, auth-server startup fix. | Added SSL handling across backend/Alembic/auth-server and the first production Railway runbook. |

Per-PR pages remain useful for implementation history:

- `docs/pr/66-driver-config.md`
- `docs/pr/67-migrations-and-repos.md`
- `docs/pr/68-rls-ci-perf-auth.md`
- `docs/pr/69-railway-ssl.md`

Read them with the correction table above in mind.

## Code Surfaces Changed by the Cutover

### Settings and Bootstrap

`src/neura/config.py` parses Postgres URL schemes, rejects MySQL, resolves
managed-database SSL, and builds `postgresql+asyncpg://` URLs. `src/neura/bootstrap.py`
constructs `DatabasePool` with Postgres host, port, user, password, database,
and `settings.postgres_ssl_mode`.

### Database Pool and SQL Helpers

`src/neura/db/connection.py` owns the asyncpg pool. It translates repository
`%s` placeholders to asyncpg `$N` placeholders, catches placeholder count
mismatches, returns dictionaries for row-producing SQL, and returns `[]` for
non-row-producing SQL.

`src/neura/db/sql_dialect.py` is now a narrow Postgres helper module. It emits
`$N` placeholders, quotes identifiers with double quotes, and builds
`INSERT ... ON CONFLICT` statements.

### Migrations

The migration chain retained its historical revisions and added Postgres
capabilities instead of replacing history with a snapshot.

Important revisions:

- `027_pgvector_extension`: installs `vector` and `pg_trgm`.
- `028_org_brain_schema`: creates Phase 0 org-brain tables with tenant ids,
  JSONB variants, personal ciphertext payload columns, queue tables, and
  indexes.
- `029_org_brain_rls`: enables and forces RLS for org-brain tables.
- `032_edges_pr_linear_lookup_index`: adds an index for reverse PR to Linear
  lookup.

### Tenant Context

`src/neura/db/tenant_context.py` defines `DEFAULT_TENANT_ID = "platform"`,
`TENANT_GUC`, `OWNER_USER_GUC`, `tenant_scope`, `owner_user_scope`, and
`with_tenant`.

The decisive behavior is that tenant and owner context must be set inside an
active transaction. Tests assert that missing transactions and empty context
values fail before touching the database.

### Auth Server

`auth-server/src/auth.ts` creates a node-postgres pool from `DATABASE_URL`.
`auth-server/src/db-utils.ts` resolves node-postgres SSL from `POSTGRES_SSL`,
`NODE_POSTGRES_SSL`, URL query params, or remote host defaults. `auth-server/src/index.ts`
ensures the `verification` table exists using Postgres DDL.

## Verification History and Current Test Anchors

Current relevant tests:

- `tests/test_config.py`
- `tests/test_db_connection.py`
- `tests/test_db_migrations_env.py`
- `tests/test_migration_env_ssl.py`
- `tests/db/test_sql_dialect.py`
- `tests/db/test_repository_dialect.py`
- `tests/test_tenant_context.py`
- `tests/db/test_org_brain_migration.py`
- `tests/db/test_org_brain_rls_migration.py`
- `tests/test_phase1_postgres_compat.py`
- `auth-server/src/auth.test.ts`

These tests are a better source of truth than the original PR narrative for
runtime behavior.

## Operational Follow-up State

The remaining operational concern is not code cutover. It is production
resource hygiene:

- confirm active Railway app services use Postgres variables;
- confirm auth-server uses `DATABASE_URL` with a Postgres scheme;
- confirm public health checks and a backend Postgres smoke pass;
- identify any old MySQL service and volume by exact production IDs before
  deletion;
- never infer resource IDs from preview environments or stale notes.

Use `docs/railway-postgres-cutover.md` for the current runbook.
