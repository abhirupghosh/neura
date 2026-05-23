---
doc_id: architecture.postgres-cutover
title: "Postgres Cutover Design: Current State and Historical Plan"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Code-grounded design note for Neura's completed move to Postgres with pgvector, including the remaining operational assumptions around Railway, migrations, auth, repositories, and tenant isolation.
machine_summary: Current Neura Postgres cutover design covering Postgres-only settings, asyncpg DatabasePool, Alembic SSL handling, pgvector migration, org-brain RLS, repository SQL helpers, Better Auth Postgres wiring, and validation tests.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- postgres-cutover
- database
- railway
- auth
- tenant-isolation
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  governed_by:
  - decisions.0013-postgres-cutover-from-mysql
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.org-brain
  - architecture.tenant-context-propagation
  - architecture.deployment
recommended_next_docs:
- architecture.tenant-context-propagation
- architecture.deployment
- architecture.security
disclosure_group: reference
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Polished structure during Phase 2 PR3 — added component table, failure modes, governing-ADR refs, normalized section to architecture-detail. Body content preserved from the existing migrated doc.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012).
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
  summary: Rewrote generated cutover plan sections against current Postgres-only runtime, Alembic, repository, auth-server, RLS, and test code.
  content_changed: true
  reviewers: []
  related_pr: null
order: 20
summary: Code-grounded design note for Neura's completed move to Postgres with pgvector, including Railway, migrations, auth, repositories, and tenant isolation.
revision: '3'
parent: docs/designs/neura-org-brain.md
locked_by: docs/designs/neura-org-brain.md#/plan-eng-review-decisions-rev-6-locked-2026-05-09 (D2)
last_reviewed: '2026-05-20'
source_paths:
  md: docs/architecture/postgres-cutover.md
  html: docs/architecture/postgres-cutover.html
---

# Postgres Cutover Design: Current State and Historical Plan

> **Companion HTML:** [postgres-cutover.html](postgres-cutover.html)

## Components

| Component | Source | Purpose |
|---|---|---|
| `Settings` | [`config.py`][config] | Rejects non-Postgres `DATABASE_URL`; resolves SSL mode. |
| `DatabasePool` | [`db/connection.py`][conn] | asyncpg pool; `%s` → `$1` placeholder rewrite. |
| Alembic env | [`db/migrations/env.py`][alembic_env] | Normalizes to `postgresql+asyncpg://`. |
| `027_pgvector_extension` | [`db/migrations/versions/027_pgvector_extension.py`][m27] | Installs `vector` + `pg_trgm`. |
| `028_org_brain_schema` | [`db/migrations/versions/028_org_brain_schema.py`][m28] | Org-brain tables (entities, edges, audit log, identity, ACL). |
| `029_org_brain_rls` | [`db/migrations/versions/029_org_brain_rls.py`][m29] | RLS + FORCE on org-brain tables. |
| `sql_dialect` | [`db/sql_dialect.py`][sql_dialect] | Postgres-native helpers (`$N`, `ON CONFLICT`, double-quoted identifiers). |
| Auth-server | [`auth-server/src/auth.ts`][auth_ts] | Better Auth standalone; Postgres-only via `pg.Pool`. |
| Tenant context | [`db/tenant_context.py`][tctx] | Transaction-local `app.current_tenant_id` GUC. |

This page is the current, code-grounded version of the Phase 0a MySQL to
Postgres cutover plan. The original 2026-05-10 plan was a sequencing document;
the repository has since moved to a Postgres-only runtime. Treat older
"dual-dialect" and MySQL rollback language in historical PR docs as context,
not as current operating guidance.

## Current State

As of 2026-05-20, Neura's application database path is Postgres-only.

| Surface | Current code contract | Source evidence |
|---|---|---|
| Settings | `DATABASE_URL` must use a Postgres scheme. `DATABASE_DIALECT` may be empty or `postgres`; `mysql` is rejected. | `src/neura/config.py`; `tests/test_config.py` |
| Runtime pool | `DatabasePool` only accepts `dialect="postgres"` and uses `asyncpg.create_pool`. Repository SQL can still use `%s` placeholders because the pool rewrites them to `$1`, `$2`, and so on. | `src/neura/db/connection.py`; `tests/test_db_connection.py` |
| Alembic | Migration URLs are normalized to `postgresql+asyncpg://`. MySQL URLs are rejected. SSL is resolved from `POSTGRES_SSL`, URL query params, or remote-host auto-detection. | `src/neura/db/migrations/env.py`; `tests/test_db_migrations_env.py`; `tests/test_migration_env_ssl.py` |
| Extensions | Migration `027_pgvector_extension` installs Postgres extensions `vector` and `pg_trgm`. | `src/neura/db/migrations/versions/027_pgvector_extension.py` |
| Org-brain schema | Migration `028_org_brain_schema` creates the tenant-scoped org-brain tables and keeps JSON columns as Postgres JSONB variants. | `src/neura/db/migrations/versions/028_org_brain_schema.py`; `tests/db/test_org_brain_migration.py` |
| RLS | Migration `029_org_brain_rls` enables and forces RLS on Phase 0 org-brain tables. Tenant tables compare `tenant_id` to `app.current_tenant_id`; personal tables also compare `owner_user_id` to `app.current_owner_user_id`. | `src/neura/db/migrations/versions/029_org_brain_rls.py`; `tests/db/test_org_brain_rls_migration.py` |
| Repository SQL | Shared helpers emit Postgres placeholders, double-quoted identifiers, and `INSERT ... ON CONFLICT` upserts. | `src/neura/db/sql_dialect.py`; `tests/db/test_sql_dialect.py`; `tests/db/test_repository_dialect.py` |
| Auth server | The standalone Better Auth service requires a Postgres `DATABASE_URL`, constructs a `pg.Pool`, and bootstrap-creates the `verification` table with Postgres DDL. | `auth-server/src/auth.ts`; `auth-server/src/index.ts`; `auth-server/src/db-utils.ts`; `auth-server/src/auth.test.ts` |
| Local and CI Postgres | Local compose and CI use `pgvector/pgvector:pg16`. | `docker-compose.yml`; `.github/workflows/ci.yml` |

## Design Decisions That Still Matter

1. **Do not collapse migration history.** The repo keeps the historical Alembic
   chain and continues forward from the current head. The cutover installed
   dialect helpers instead of replacing the migration stack with a one-time
   snapshot.

2. **Normalize Postgres URLs at the edge.** `Settings` parses `postgres://`,
   `postgresql://`, and `postgresql+asyncpg://` into `POSTGRES_*` fields. Alembic
   normalizes supported Postgres schemes to `postgresql+asyncpg://`.

3. **Resolve TLS consistently.** Runtime and Alembic both use the same effective
   SSL order: explicit `POSTGRES_SSL`, then `ssl` or `sslmode` query parameter,
   then `require` for non-localhost hosts and no SSL for local development.

4. **Use transaction-local GUCs for RLS.** RLS policies read
   `current_setting('app.current_tenant_id', true)` and, for personal tables,
   `current_setting('app.current_owner_user_id', true)`. The application sets
   those with `set_config(..., true)` inside a transaction.

5. **Keep SQL portability centralized only where it still exists.** New runtime
   SQL should be Postgres-native. Remaining MySQL references in migration
   helpers and a few repository fallback branches are historical compatibility
   residue; the real `DatabasePool` cannot select MySQL.

## Implementation Inventory

### Configuration and Runtime Pool

`src/neura/config.py` is the gatekeeper. It rejects non-Postgres URL schemes,
always reports `database_dialect == "postgres"`, and builds
`database_url_postgres_async` for SQLAlchemy and Alembic. Special characters in
credentials and database names are percent-encoded.

`src/neura/bootstrap.py` creates `DatabasePool` only when Postgres settings are
configured. The pool gets `settings.postgres_ssl_mode`, so Railway and other
managed hosts receive an asyncpg `ssl` argument while local Docker does not.

`src/neura/db/connection.py` owns the asyncpg pool, connection health checks,
placeholder translation, and row-vs-command routing. `execute()` returns
`list[dict]` for row-producing SQL and `[]` for mutation SQL. `execute_many()`
returns `0` because asyncpg does not expose an affected-row count from
`executemany`.

### Alembic and Migrations

`src/neura/db/migrations/env.py` rejects MySQL inputs. It accepts a direct
`DATABASE_URL`, builds a URL from `POSTGRES_*`, or uses Alembic's fallback URL,
then normalizes to `postgresql+asyncpg://`.

The migration chain includes:

- `027_pgvector_extension`: installs `vector` and `pg_trgm` on Postgres.
- `028_org_brain_schema`: creates `source_acl_state`, `entities`,
  `entities_personal`, `edges`, `edges_personal`, `entity_audit_log`,
  `person_identifier`, `projection_dependency`, `ambiguous_reference`,
  `retrieval_audit_log`, `redactions`, `fact_schema`, `typed_facts`,
  `ingest_events`, and `enrich_queue`.
- `029_org_brain_rls`: enables and forces RLS on the org-brain tables.
- `032_edges_pr_linear_lookup_index`: adds the reverse lookup index for PR to
  Linear companion queries.

### Repository Layer

The base repository now has a working asyncpg transaction adapter. Transactional
code receives an asyncpg connection plus a small cursor facade that implements
`execute`, `fetchone`, `fetchall`, and `rowcount` over asyncpg command tags.

Shared SQL helpers in `src/neura/db/sql_dialect.py` are Postgres-only. They
build `$N` placeholders, double-quote identifiers such as `"key"`, and render
`INSERT ... ON CONFLICT` statements. Tests assert that upsert-heavy repositories
do not emit `ON DUPLICATE KEY UPDATE` or `%s` in Postgres-native helper output.

Tenant-scoped org-brain repositories use explicit tenant context. For example,
`IngestEventRepository` wraps queue reads and writes in `with_tenant`, and
`SourceEventMaterializer` materializes entities and edges inside one tenant
transaction.

### Auth Server

The Better Auth service is also Postgres-only. `auth-server/src/auth.ts`
rejects non-Postgres URLs and creates a `pg.Pool`. `auth-server/src/db-utils.ts`
resolves `POSTGRES_SSL`, `NODE_POSTGRES_SSL`, `sslmode`, `ssl`, and remote-host
defaults into the node-postgres SSL option. `auth-server/src/index.ts` ensures
the magic-link `verification` table exists with Postgres-safe quoted
`createdAt` and `updatedAt` columns.

Operators must set `DATABASE_URL` on auth-server. `AUTH_DATABASE_URL` is not
read by the code.

## Tenant Isolation Boundary

The cutover did more than swap drivers. It also established the tenant context
contract used by Phase 0 org-brain RLS:

- `TenantContextMiddleware` stores `request.state.tenant_id`, currently always
  `platform`.
- `tenant_scope(conn, tenant_id, owner_user_id=None)` requires an active
  transaction and binds the tenant and optional owner GUCs.
- `with_tenant(pool, tenant_id, owner_user_id=None)` acquires an asyncpg
  connection, opens a transaction, applies the GUCs, and yields the connection.
- Personal-tier tables require both tenant and owner context.

Read the dedicated architecture note in
`docs/designs/neura-tenant-context-propagation.md` before adding or changing
RLS-protected query paths.

## Validation Anchors

Use these tests as the current regression map:

- `tests/test_config.py`: Postgres-only settings, URL parsing, and SSL rules.
- `tests/test_db_connection.py`: asyncpg pool behavior, placeholder translation,
  `execute`, `execute_many`, and health checks.
- `tests/test_db_migrations_env.py` and `tests/test_migration_env_ssl.py`:
  Alembic URL and SSL resolution.
- `tests/db/test_sql_dialect.py` and `tests/db/test_repository_dialect.py`:
  Postgres helper output and repository upsert SQL.
- `tests/test_tenant_context.py`: transaction-local GUC binding and middleware
  request-state behavior.
- `tests/db/test_org_brain_migration.py` and
  `tests/db/test_org_brain_rls_migration.py`: org-brain schema and RLS policy
  coverage.
- `tests/test_phase1_postgres_compat.py`: compatibility checks for the audited
  MySQL-only leftovers after Postgres-only cleanup.

## Operational Boundary

Production recovery is now Postgres-first. Do not set `DATABASE_DIALECT=mysql`,
point app services at a MySQL URL, or use historical rollback steps from old PR
pages. Use the Railway runbook for the current operational procedure and
recovery paths.

## Failure modes

- **Non-Postgres `DATABASE_URL` at app boot.** Settings rejects with
  `ValueError`; container exits. Mitigation: validate the URL scheme
  before deploy via `infisical secrets get DATABASE_URL --env=prod`.
- **SSL mismatch on managed Postgres.** Railway rejects unencrypted
  connections. `postgres_ssl_mode` defaults to `require` for non-local
  hosts; explicit override via `POSTGRES_SSL=disable` for local.
- **Migration regression on pgvector extension.** `027_pgvector_extension`
  expects the `vector` extension to be available; Railway's
  `pgvector/pgvector:pg16` image carries it. Plain Postgres images don't —
  the migration `CREATE EXTENSION` fails.
- **Tenant context missing on RLS-protected query.** Documented in
  [`tenant-context-propagation.md`](tenant-context-propagation.md).
  Queries return `[]` silently.
- **Asyncpg `executemany` rowcount = 0.** asyncpg does not expose an
  affected-row count from `executemany`. `DatabasePool.execute_many()`
  returns 0 by contract; callers needing counts must use single
  executes in a transaction.

[config]: ../../src/neura/config.py
[conn]: ../../src/neura/db/connection.py
[alembic_env]: ../../src/neura/db/migrations/env.py
[m27]: ../../src/neura/db/migrations/versions/027_pgvector_extension.py
[m28]: ../../src/neura/db/migrations/versions/028_org_brain_schema.py
[m29]: ../../src/neura/db/migrations/versions/029_org_brain_rls.py
[sql_dialect]: ../../src/neura/db/sql_dialect.py
[auth_ts]: ../../auth-server/src/auth.ts
[tctx]: ../../src/neura/db/tenant_context.py
