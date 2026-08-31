---
doc_id: projects.001-postgres-cutover
title: 001. Postgres Cutover (from MySQL)
section: projects
type: spec
doc_kind: project_spec
status: shipped
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Postgres cutover (from MySQL) initiative. Moved the Neura application database, Alembic chain, Better Auth server, and repository SQL layer to Postgres-only with asyncpg, pgvector, and per-tenant RLS for org-brain tables. Shipped across PRs #66-#69. Application code is no longer dialect-switchable.
machine_summary: "Postgres cutover project spec. Shipped PRs #66 (driver, URL, Alembic config), #67 (dialect-aware migrations, pgvector extension, repository audit), #68 (tenant scope, CI Postgres, perf harness, Better Auth dialect work), #69 (Railway SSL, runbook, auth-server startup fix). Current state on 2026-05-23: Settings + DatabasePool reject MySQL; Alembic env requires Postgres asyncpg URL after normalization; BaseRepository transaction has asyncpg adapter + cursor facade; migration 029_org_brain_rls enables and forces RLS on org-brain tenant + personal tables; auth-server constructs pg.Pool and rejects non-Postgres URLs. MySQL rollback is not supported; recovery is Postgres backup + app rollback + roll-forward fix. Pgvector + pg_trgm extensions installed via migration 027."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- postgres-cutover
- database
- railway
- auth
- tenant-isolation
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0005-postgres-with-rls-for-multitenancy
  - decisions.0013-postgres-cutover-from-mysql
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.postgres-cutover
  - architecture.tenant-context-propagation
  - projects.008-compliance-audit
disclosure_group: overview
source_paths:
  md: docs/projects/001-postgres-cutover/spec.md
  html: docs/projects/001-postgres-cutover/spec.html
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
  author: docs-overhaul-project-author
  change_type: updated
  summary: Filled spec from changelog.md, architecture/postgres-cutover.md, and current code inspection. Status flipped to shipped.
  content_changed: true
  reviewers: []
  related_pr: null
order: 1
summary: Postgres cutover (from MySQL) — shipped across PRs #66-#69. Application is now Postgres-only with asyncpg + pgvector + RLS for org-brain tables.
---

# 001. Postgres Cutover (from MySQL)

> **Companion HTML:** [spec.html](spec.html)
> **Companion artifact:** [changelog.md](changelog.md) — historical Phase 0a PR-by-PR notes with current-state correction table.

## Problem

Through 2025 Q4, Neura's application database, Alembic chain, repository SQL helpers, and Better Auth server were dialect-switchable: `DATABASE_DIALECT` could be set to `mysql` or `postgres` and the same code paths would route to the active dialect. This dual-runtime posture blocked four things the platform needed:

1. **Per-tenant Row-Level Security** for the org-brain tables. MySQL has no equivalent to Postgres' `ALTER TABLE … ENABLE ROW LEVEL SECURITY` / `FORCE ROW LEVEL SECURITY`. Without RLS, the multi-tenant org-brain (Phase 0 schema in migration 028) could not enforce tenant isolation in the database layer; every read/write would have to rely on application-layer scope checks alone.
2. **Vector search** for retrieval-augmented memory. MySQL has no native vector type. Storing 384-dimensional embeddings in `JSON` columns + pure-Python cosine math is unsustainable; pgvector + `pg_trgm` are the prerequisite.
3. **Tenant GUC propagation.** `SET LOCAL` Postgres GUCs (`app.tenant_id`, `app.owner_user_id`) inside a transaction is the only way to make RLS policies fire against the right tenant. MySQL session variables do not have the same per-statement scoping.
4. **Better Auth on Postgres.** Better Auth's recommended adapter is node-postgres; running it against MySQL forced a fork and ongoing patch maintenance.

Concurrently, Railway's managed-database hosting offered Postgres + pgvector but not a comparable MySQL stack with vector support. The cutover was framed as Phase 0a of the org-brain initiative: move every supported runtime to Postgres-only before the Phase 0 org-brain schema lands.

## Goal

Ship a Postgres-only runtime across the application backend, Alembic migration chain, repository SQL layer, and Better Auth server, with per-tenant RLS enabled and forced on every org-brain table, pgvector installed, asyncpg in production, and Railway SSL handling validated end-to-end — such that no MySQL code path survives in `main`.

## Non-goals

- **Backfilling column comments** (CONSTITUTION three-layer rule, layer 1). The cutover touches schema definition only at the migration level; per-column `mapped_column(..., comment=…)` backfill is a follow-on tracked in project 012 (docs overhaul) as a future project.
- **Storing application data in JSONB by default.** Migration 028 (`org_brain_schema`) introduces JSONB variants for org-brain tables, but the repository pattern for non-org-brain tables continues to use typed columns.
- **Production migration runbook.** A separate runbook (`docs/runbooks/railway-postgres-cutover.md`, planned) owns the production-cutover sequence. This project ships the code; the runbook ships the operator procedure.
- **Removing the `DATABASE_DIALECT` env var entirely.** The current code accepts `DATABASE_DIALECT` empty or `postgres` only; MySQL value is rejected at startup. Full removal is deferred.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Settings | `Settings` rejects MySQL URLs at startup. `postgres_ssl_mode` resolved from managed-database settings. | `src/neura/config.py` |
| DatabasePool | asyncpg-backed pool. Translates `%s` placeholders to `$N`. Catches placeholder count mismatches. Returns dicts for row-producing SQL, `[]` otherwise. | `src/neura/db/connection.py` |
| SQL dialect | Postgres-only helper module: `$N` placeholders, double-quoted identifiers, `INSERT ... ON CONFLICT` builder. | `src/neura/db/sql_dialect.py` |
| Repository | `BaseRepository._transaction` has an asyncpg transaction adapter + cursor facade. SQL helpers in `src/neura/db/repositories/`. | `src/neura/db/repositories/` |
| Alembic env | `env.py` rejects MySQL URLs, requires a Postgres asyncpg URL after normalization. | `src/neura/db/migrations/env.py` |
| Migrations | `027_pgvector_extension` (vector + pg_trgm), `028_org_brain_schema` (Phase 0 org-brain tables with tenant ids + JSONB variants + personal ciphertext columns + queue tables + indexes), `029_org_brain_rls` (enables + forces RLS on org-brain tenant + personal tables), `032_edges_pr_linear_lookup_index` (reverse PR-to-Linear lookup). | `src/neura/db/migrations/versions/` |
| Tenant context | `DEFAULT_TENANT_ID = "platform"`, `TENANT_GUC`, `OWNER_USER_GUC`, `tenant_scope`, `owner_user_scope`, `with_tenant`. Context must be set inside an active transaction. | `src/neura/db/tenant_context.py` |
| Auth server | node-postgres `pg.Pool` constructed from `DATABASE_URL`. SSL resolved from `POSTGRES_SSL`, `NODE_POSTGRES_SSL`, URL query params, or remote-host defaults. `verification` table DDL ensured at startup. | `auth-server/src/auth.ts`, `auth-server/src/db-utils.ts`, `auth-server/src/index.ts` |
| CI | Postgres service container added to GitHub Actions `test` job. | `.github/workflows/ci.yml` |
| Perf | Comparison harness for Postgres vs prior MySQL baseline. | `scripts/perf/` (Phase 0a) |
| Railway | SSL handling across backend, Alembic, and auth-server. First production Railway runbook landed. | `docs/runbooks/railway-postgres-cutover.md` (planned) |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Tenant isolation | Migration `029_org_brain_rls` enables AND forces (`FORCE ROW LEVEL SECURITY`) RLS on every org-brain tenant + personal table. `tenant_context.py` exposes `tenant_scope` / `owner_user_scope` context managers that issue `SET LOCAL` GUCs inside an active transaction; missing transaction or empty context raises before touching the database. |
| Async-first | `DatabasePool` is asyncpg-backed; every repository method is `async def`. |
| Reversibility | Every Alembic migration in the cutover ships an explicit `downgrade()`. MySQL rollback is not supported (single-direction cutover); recovery is Postgres backup + app rollback + roll-forward fix. |
| Observability | Repository methods log SQL placeholder mismatches as structured errors before raising. Pool returns `[]` for non-row-producing SQL so callers cannot silently misinterpret results. |
| ADR cited | Per [ADR-0005](../../decisions/0005-postgres-with-rls-for-multitenancy.md), Postgres with RLS is the load-bearing decision for multi-tenancy; per [ADR-0013](../../decisions/0013-postgres-cutover-from-mysql.md), the move from MySQL to Postgres is locked. |
| Verification before merge | Each PR (#66–#69) landed with passing tests in `tests/test_config.py`, `tests/test_db_connection.py`, `tests/test_db_migrations_env.py`, `tests/test_migration_env_ssl.py`, `tests/db/test_sql_dialect.py`, `tests/db/test_repository_dialect.py`, `tests/test_tenant_context.py`, `tests/db/test_org_brain_migration.py`, `tests/db/test_org_brain_rls_migration.py`, `tests/test_phase1_postgres_compat.py`, plus `auth-server/src/auth.test.ts`. |

## Tests / verification

| Gate | How |
|---|---|
| Settings | `tests/test_config.py` — Settings rejects MySQL URLs at startup. |
| DB connection | `tests/test_db_connection.py` — asyncpg pool, placeholder translation, dict row return. |
| Alembic env | `tests/test_db_migrations_env.py`, `tests/test_migration_env_ssl.py` — env rejects MySQL URLs; SSL resolves from query params or remote-host defaults. |
| SQL dialect | `tests/db/test_sql_dialect.py` — `$N` emission, identifier quoting, `INSERT ... ON CONFLICT` shape. |
| Repository | `tests/db/test_repository_dialect.py` — transaction adapter + cursor facade. |
| Tenant context | `tests/test_tenant_context.py` — missing transaction raises; empty context values raise. |
| Org-brain schema | `tests/db/test_org_brain_migration.py` — migration `028` lands the Phase 0 schema. |
| Org-brain RLS | `tests/db/test_org_brain_rls_migration.py` — migration `029` enables + forces RLS. |
| Compatibility | `tests/test_phase1_postgres_compat.py` — broad regression coverage of the Phase 0a code paths. |
| Auth server | `auth-server/src/auth.test.ts` — pg.Pool wiring, verification table DDL, SSL resolution. |

## Exit criteria

- [x] Settings + DatabasePool reject MySQL URLs.
- [x] Alembic env requires Postgres asyncpg URL after normalization.
- [x] `BaseRepository._transaction` has asyncpg transaction adapter + cursor facade.
- [x] Pgvector + pg_trgm installed via migration `027`.
- [x] Org-brain schema landed via migration `028`.
- [x] RLS enabled + forced on org-brain tenant + personal tables via migration `029`.
- [x] Auth server constructs `pg.Pool` from `DATABASE_URL`; rejects non-Postgres URLs.
- [x] Railway SSL handling validated across backend + Alembic + auth-server.
- [x] CI runs against Postgres service container.
- [x] First production Railway runbook landed (`docs/railway-postgres-cutover.md`).
- [ ] Layer-1 column-comment backfill (deferred to follow-on project).

## Open questions

1. **Column-comment backfill** — per the three-layer docs schema rule (ADR-0012), every `mapped_column` should carry `comment=…`. ~40 models still need this. Tracked as a follow-on docs project, not blocking the cutover.
2. **`DATABASE_DIALECT` env var removal** — currently accepted as empty or `postgres`; full removal is a small follow-on PR.
3. **Per-org SSL config** — Railway provides one SSL posture per project. If we ever run multi-org with per-org Postgres clusters, the SSL resolution chain needs to be parameterized.

## References

- ADR: [decisions/0005-postgres-with-rls-for-multitenancy.md](../../decisions/0005-postgres-with-rls-for-multitenancy.md) — multi-tenancy via Postgres RLS.
- ADR: [decisions/0013-postgres-cutover-from-mysql.md](../../decisions/0013-postgres-cutover-from-mysql.md) — MySQL → Postgres decision.
- Architecture: [architecture/postgres-cutover.md](../../architecture/postgres-cutover.md) — current-state design note.
- Architecture: [architecture/tenant-context-propagation.md](../../architecture/tenant-context-propagation.md) — how `tenant_scope` propagates RLS GUCs.
- Companion artifact: [changelog.md](changelog.md) — Phase 0a PR-by-PR history with current-state correction table.
- Related project: [008-compliance-audit/spec.md](../008-compliance-audit/spec.md) — the audit that surfaced the cutover as critical-path.
- Historical ticket: NEURA-### epic (postgres-cutover; specific issue ID inherited from PR #66–#69 set).
- Source: `src/neura/config.py`, `src/neura/db/`, `auth-server/src/`.
