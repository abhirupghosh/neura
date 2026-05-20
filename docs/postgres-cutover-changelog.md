---
doc_id: initiative.postgres-cutover-changelog
title: Postgres Cutover Changelog (Phase 0a)
section: projects
type: project
doc_kind: initiative_changelog
status: historical
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Historical changelog for the four-PR Phase 0a stack that moved Neura
  toward a Postgres-capable deployment.
machine_summary: Phase 0a Postgres cutover changelog summarizing PRs 66-69, dialect
  routing, module changes, operational state, out-of-scope items, and verification
  evidence.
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
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - design.neura-postgres-cutover
  - runbook.railway-postgres-cutover
disclosure_group: projects
source_paths:
  md: docs/postgres-cutover-changelog.md
  html: docs/postgres-cutover-changelog.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - created_at
  - machine_summary
changelog:
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 30
summary: Historical changelog for the four-PR Phase 0a stack that moved Neura toward
  a Postgres-capable deployment.
---

# Postgres Cutover Changelog (Phase 0a)

This historical document catalogs the four-PR Phase 0a cutover stack that turned Neura into a dialect-aware, MySQL-or-Postgres deployment at the time. Pairs with the [Railway cutover runbook](./railway-postgres-cutover.md) and the [Phase 0a plan](../.context/attachments/pasted_text_2026-05-09_23-10-56.txt).

> **Stale rollback warning:** after the Postgres-only removal patch, any MySQL fallback, MySQL rollback, or dual-dialect cleanup notes below are historical context only. Operators must not switch production services back to MySQL.

> **Looking for per-PR detail?** Each PR has its own browseable HTML page under `docs/pr/`:
> - [PR #66 — Driver + URL + Alembic config](./pr/66-driver-config.html)
> - [PR #67 — Dialect-aware migrations + repository audit](./pr/67-migrations-and-repos.html)
> - [PR #68 — RLS + CI + Perf gate + Better Auth dialect](./pr/68-rls-ci-perf-auth.html)
> - [PR #69 — Railway SSL + runbook + auth-server fix](./pr/69-railway-ssl.html)
>
> Browse all docs from [`docs/index.html`](./index.html); browse all documented PRs from [`docs/pr/index.html`](./pr/index.html).

## Why this exists

Phase 0a is the prerequisite for everything else in Phase 0 — entity-graph schema, RLS, hybrid retrieval, the event queue. Three constraints shaped the work:

1. **Engine swap is invasive.** 27 Alembic migrations, ~28 repository files, the existing `DatabasePool`, the auth-server, and Better Auth all had to switch dialect together.
2. **Production has live data.** Cutover cannot drop reads or duplicate-write — the code now supports running both engines simultaneously.
3. **RLS lands here, not later.** Adding Row-Level Security after Phase 0b/c/d ships would be a per-repository retrofit. The scaffolding goes in now so Phase 0b's first migration can `CREATE POLICY` as a one-liner.

## The stack at a glance

| PR | Branch | Step(s) | Commits | Stacked on |
|---|---|---|---|---|
| [#66](https://github.com/abhirupghosh/neura/pull/66) | `feat/postgres-cutover-step-1-driver-config-v1` | 1 — driver + URL + Alembic config | `a757da3` | `main` |
| [#67](https://github.com/abhirupghosh/neura/pull/67) | `feat/postgres-cutover-step-2-migrations` | 2 — dialect-aware migrations + 027_pgvector + docker-compose; 3 — repo audit + DatabasePool execute() Postgres path | `7715710`, `916a244` | #66 |
| [#68](https://github.com/abhirupghosh/neura/pull/68) | `feat/postgres-cutover-step-4-rls-scaffolding` | 4 — RLS tenant scope; 6 — CI Postgres container; 8 — perf baseline harness; 5 — Better Auth dialect detection | `83c3c43`, `ed9e021`, `69b9010`, `4bac9e9` | #67 |
| [#69](https://github.com/abhirupghosh/neura/pull/69) | `feat/postgres-cutover-step-7-railway-ssl` | Railway SSL support + cutover runbook + `index.ts` dialect fix | `734a2f0`, `375a6e6` | #68 |

**Aggregate diff vs `main`:** 60 files changed, +3,125 / −247.

## Architecture: how dialect routing works

```
                         DATABASE_URL=postgresql+asyncpg://...
                                or
                         DATABASE_URL=mysql+pymysql://...
                                │
                                ▼
                    ┌───────────────────────┐
                    │ Settings.database_    │
                    │ dialect (config.py)   │  resolves: explicit env →
                    │                       │             URL scheme →
                    └──────────┬────────────┘             default "mysql"
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
       ┌────────────┐    ┌──────────┐    ┌──────────────┐
       │DatabasePool│    │ Alembic  │    │ Better Auth  │
       │(connection │    │ env.py   │    │ (auth-server)│
       │   .py)     │    │          │    │              │
       └─────┬──────┘    └─────┬────┘    └──────┬───────┘
             │                 │                │
       ┌─────┴─────┐     ┌─────┴────┐     ┌─────┴─────┐
       ▼           ▼     ▼          ▼     ▼           ▼
   asyncpg     aiomysql  asyncpg   pymysql  pg.Pool   mysql2
                         (async)   (sync)
```

Every entry point reads the same `database_dialect` value, so flipping `DATABASE_DIALECT=postgres` (or just changing the URL scheme) reroutes the runtime, the migrator, and the auth server in lockstep.

## PR #66 — Driver + URL + Alembic config (Step 1)

Purely additive scaffolding. No behavior change for MySQL deploys.

### New / modified

- **`pyproject.toml`** — adds `asyncpg>=0.29.0`. Keeps `aiomysql` for the cutover window.
- **`src/neura/config.py`** — `Settings` gains `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DATABASE`, `POSTGRES_SSL` fields. New `database_dialect` property resolves from explicit `DATABASE_DIALECT` env → URL scheme → defaults to `"mysql"`. New `async_database_url` / `sync_database_url` properties emit dialect-correct URLs.
- **`src/neura/db/connection.py`** — `DatabasePool(dialect="mysql")` constructor arg. `dialect="postgres"` routes `connect()`/`disconnect()`/`health_check()` through `asyncpg.create_pool`. `execute()` and `execute_many()` raise `NotImplementedError` on the Postgres path until Step 3.
- **`src/neura/db/migrations/env.py`** — URL-scheme detection: MySQL paths stay sync (pymysql); Postgres runs `async_engine_from_config` + `connection.run_sync`.
- **`.env.example`** — documents `DATABASE_DIALECT` and the `POSTGRES_*` variables.

### Tests added

- 10 settings tests: dialect resolution priority, URL parsing, async/sync URL emission.
- 13 pool tests: dialect validation, asyncpg connect/disconnect (mocked), health-check routing.

## PR #67 — Dialect-aware migrations + repo audit (Steps 2 + 3)

The big one. Migrations and every repository now run cleanly on both engines.

### Step 2 — Migrations (commit `7715710`)

**New helpers — `src/neura/db/migrations/dialect_helpers.py`:**

- `updated_at_default()` — emits the right `server_default` for `created_at`/`updated_at` on each dialect.
- `install_updated_at_trigger(table)` / `drop_updated_at_trigger(table)` — Postgres `BEFORE UPDATE` trigger that replaces MySQL's `ON UPDATE CURRENT_TIMESTAMP`.
- `boolean_default(value: bool)` — `'1'` / `'0'` on MySQL, `true` / `false` on Postgres.

**New migration — `versions/027_pgvector_extension.py`:**

```python
def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
```

No-op on MySQL. The extension is `vector`, not `pgvector` — that's the actual extension name from the pgvector project.

**Rewrites in 14 migrations** (001, 003, 004, 005, 015, 016, 017, 019, 020, 022, 023, 024, 025, 026):

- `sa.JSON` → `sa.JSON().with_variant(postgresql.JSONB(), "postgresql")` everywhere it stores structured data (project integrations, artifacts, conversation `tool_calls` / `attachments`, llm_usage_events).
- `sa.Enum(...)` → `sa.Enum(..., name="explicit_name")` so Postgres ENUM types don't collide.
- Boolean columns use `boolean_default(True/False)` instead of literal `'1'`/`'0'`.
- `ON UPDATE CURRENT_TIMESTAMP` is replaced by `install_updated_at_trigger` calls (5 tables: artifacts, conversations, github_app_config, github_app_installations, project_integrations).
- `INSERT IGNORE` → `INSERT ... ON CONFLICT DO NOTHING` where the seed migrations needed idempotency.
- `is_active = 1` predicates → `is_active = TRUE`.

**`docker-compose.yml`** — adds `pgvector/pgvector:pg16` service alongside MySQL on port `5433`. New `postgres_data` volume.

### Step 3 — Repositories + DatabasePool execute (commit `916a244`)

**New module — `src/neura/db/sql_dialect.py`:**

- `placeholder(n, dialect)` — `%s` for MySQL, `$N` for Postgres.
- `placeholders(count, dialect)` — comma-joined sequence.
- `quote_ident(name, dialect)` — backticks for MySQL, double-quotes for Postgres (handles reserved words like `key`).
- `upsert_sql(table, insert_columns, conflict_columns, update_columns, dialect)` — emits MySQL `INSERT ... ON DUPLICATE KEY UPDATE col=VALUES(col)` or Postgres `INSERT ... ON CONFLICT (col) DO UPDATE SET col=EXCLUDED.col`.

**`src/neura/db/connection.py`:**

- Postgres `execute()` / `execute_many()` paths via asyncpg.
- `_translate_placeholders(sql, count)` — auto-converts `%s` → `$1, $2, …` so existing repo SQL is portable.
- `_looks_like_select(sql)` — routes to `conn.fetch()` (returns rows) vs `conn.execute()` (returns nothing).
- `fetchval_postgres(sql, args)` — for `INSERT ... RETURNING id` style queries.

**`src/neura/db/repositories/base.py`:**

- `BaseRepository._dialect` property reads from `self.pool.dialect`.
- `_execute_insert()` uses `LAST_INSERT_ID()` on MySQL, `RETURNING id` on Postgres.
- `_transaction()` raises `NotImplementedError` on Postgres for now (3 callers continue on MySQL; asyncpg transactions land in Phase 0b).

**13 repositories refactored** to route their upserts through `sql_dialect.upsert_sql`:

`linear_workflow_state_repo`, `linear_team_repo` (uses `quote_ident("key")`), `linear_issue_repo` (dynamic columns), `linear_oauth_config_repo`, `slack_oauth_config_repo`, `github_app_config_repo`, `github_app_installations_repo`, `user_github_installations_repo` (compound conflict target), `user_devin_tokens_repo`, `user_chatgpt_tokens_repo`, `user_linear_tokens_repo`, `user_slack_tokens_repo`, `project_member_repo` (also `FIELD()` → `CASE` for role ordering).

**`src/neura/bootstrap.py`** — `DatabasePool` constructor selects Postgres host/port when `settings.database_dialect == "postgres"`. `_db_configured` gates on `MYSQL_PASSWORD` or `POSTGRES_PASSWORD` per dialect.

### Tests added

- 23 unit tests in `tests/db/test_sql_dialect.py`.
- 28 unit tests in `tests/db/test_repository_dialect.py` (parametrized matrix across both dialects).

## PR #68 — RLS scaffolding + CI + perf gate + Better Auth (Steps 4, 6, 8, 5)

Four small, independent additions bundled because they're all infrastructure and none of them block each other.

### Step 4 — Tenant scope (commit `83c3c43`)

**New module — `src/neura/db/tenant_context.py`:**

- `DEFAULT_TENANT_ID = "platform"` — single-tenant default for v1.
- `tenant_scope(conn, tenant_id)` async context manager — binds the GUC via `set_config(name, value, is_local=true)` so the value clears on transaction commit/rollback (safe to return the connection to the pool).
- `with_tenant(pool, tenant_id)` — acquires a connection, opens a transaction, applies the scope. No-op on MySQL so call sites work on both dialects during the cutover window.

**Why `set_config(..., is_local=true)` instead of `SET LOCAL`:** Postgres' `SET LOCAL` doesn't accept bound parameters. `set_config` does, which keeps tenant_id outside the SQL string and immune to injection.

**`src/neura/server/middleware.py`** — `TenantContextMiddleware` stashes `request.state.tenant_id` (defaults to `DEFAULT_TENANT_ID`). Wired into the FastAPI middleware stack in `main.py`.

**Why now:** RLS policies arrive when entity tables ship in Phase 0b — Phase 0a only installs the convention so the first entity migration can `CREATE POLICY tenant_isolation ON entities USING (tenant_id = current_setting('app.current_tenant_id'))` as a one-liner.

### Step 6 — CI (commit `ed9e021`)

**`.github/workflows/ci.yml`:**

- New `pgvector/pgvector:pg16` service alongside MySQL on port 5432.
- Test step exposes `POSTGRES_*` env vars alongside `MYSQL_*` so dialect-aware tests can reach either store.
- New "Verify Alembic migrations apply on Postgres" step runs `alembic upgrade head` against Postgres on every PR — catches Postgres-only DDL regressions before they reach prod.

### Step 8 — Perf baseline harness (commit `69b9010`)

**`scripts/perf_baseline.py`** — synthetic load against the 10 hot endpoints listed in the cutover plan; writes `{endpoint: {p50_ms, p95_ms, p99_ms, samples}}` JSON. Webhook POSTs are off by default (need valid HMAC); `--include-webhooks` enables them.

**`tests/test_spike_postgres_perf.py`** (D11 gate) — fails when any endpoint's Postgres p95 exceeds 110% of MySQL baseline. Skips inert until `POSTGRES_PERF_CURRENT` env var points at a current measurement.

**`tests/fixtures/mysql_perf_baseline.json`** — placeholder; replace pre-cutover with real numbers from prod MySQL.

### Step 5 — Better Auth dialect detection (commit `4bac9e9`)

**`auth-server/src/auth.ts`:**

- `isPostgresUrl(url)` classifier and `createDbPool(databaseUrl)` factory.
- `postgres://` and `postgresql://` URLs are routed through `pg.Pool` via dynamic import (so MySQL-only deploys don't need `pg` resolved at startup).
- `mysql://` URLs continue to use `mysql2/promise`.

**`auth-server/package.json`** — adds `pg ^8.13.1` and `@types/pg ^8.11.10`.

**`docker-compose.yml`** — `AUTH_DATABASE_URL` env var lets local dev point auth-server at Postgres while keeping MySQL as the default.

**4 new bun:test cases** for the URL-scheme classifier.

## PR #69 — Railway SSL + runbook + `index.ts` fix

### Step 7 — SSL support (commit `734a2f0`)

Railway's managed Postgres rejects unencrypted connections. asyncpg defaults to no SSL, so this PR closes the gap.

**`src/neura/config.py`** — new `POSTGRES_SSL` field (`prefer` | `require` | `verify-full` | `disable`). `postgres_ssl_mode` property reads from the URL query string first (`?ssl=require` or `?sslmode=require`), then falls back to the env var.

**`src/neura/db/connection.py`** — `_create_pool_postgres()` now passes `ssl=` to `asyncpg.create_pool()` based on the resolved mode. `verify-full` builds an `ssl.create_default_context()`, `require` passes the string directly to asyncpg, `disable` skips it.

**`src/neura/db/migrations/env.py`** — Alembic's async path strips the `?ssl=` query param from the URL before constructing the engine, then injects the right `connect_args={"ssl": ...}`. Without this, asyncpg crashes because SQLAlchemy's URL parser doesn't recognize the asyncpg-specific `ssl` param.

**`docs/railway-postgres-cutover.md`** — step-by-step Railway runbook: provision Postgres, wire env vars, run migrations, run Better Auth migrate, re-seed users. Covers both the managed-plugin path and the pgvector-image fallback.

**Tests added — `tests/test_migration_env_ssl.py`** (~10 tests): URL strip + reinject logic, query-string SSL mode, env-var fallback, `verify-full` context creation.

### Auth-server fix (commit `375a6e6`)

Surfaced during local validation. `auth-server/src/index.ts:23` had a hardcoded `mysql2/promise` startup migration for the `verification` table, with MySQL-only DDL (`DATETIME`, `ON UPDATE CURRENT_TIMESTAMP`, `INDEX (col)` inline). Booting against Postgres would have logged "continuing anyway" and then crashed when Better Auth tried to write a magic-link token to a missing table.

The fix factors the bootstrap into `ensureVerificationTable(url)` that reuses the same `isPostgresUrl()` classifier as `auth.ts`. Postgres path emits `TIMESTAMP`, double-quoted camelCase columns to match Better Auth's expectations, and a separate `CREATE INDEX IF NOT EXISTS`.

## New code surfaces (modules added in this stack)

| Module | Purpose |
|---|---|
| `src/neura/db/sql_dialect.py` | Portable `placeholder`, `quote_ident`, `upsert_sql` helpers. |
| `src/neura/db/tenant_context.py` | `tenant_scope` + `with_tenant` for Phase 0b RLS. |
| `src/neura/db/migrations/dialect_helpers.py` | `updated_at_default`, trigger install/drop, `boolean_default`. |
| `src/neura/db/migrations/versions/027_pgvector_extension.py` | `vector` + `pg_trgm` extension install on Postgres. |
| `scripts/perf_baseline.py` | p95 harness for the 10 hot endpoints. |
| `tests/db/test_sql_dialect.py` | 23 unit tests. |
| `tests/db/test_repository_dialect.py` | 28 dialect-matrix tests. |
| `tests/test_tenant_context.py` | 9 tests for `tenant_scope` + `TenantContextMiddleware`. |
| `tests/test_migration_env_ssl.py` | ~10 tests for the asyncpg SSL strip/reinject. |
| `tests/test_spike_postgres_perf.py` | D11 perf regression gate. |
| `tests/fixtures/mysql_perf_baseline.json` | Placeholder baseline (regen pre-cutover). |
| `docs/railway-postgres-cutover.md` | Operational runbook. |
| `docs/postgres-cutover-changelog.md` | This document. |

## Operational state

### What flips production to Postgres

```bash
# On the backend + worker services:
DATABASE_URL=postgresql+asyncpg://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?ssl=require
DATABASE_DIALECT=postgres

# On the auth-server service:
AUTH_DATABASE_URL=postgres://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?sslmode=require
```

Then once: `railway run --service backend uv run alembic upgrade head`, `railway run --service auth-server bun x auth@latest migrate`, `railway run --service backend uv run python scripts/seed_users.py`.

Full runbook: [`railway-postgres-cutover.md`](./railway-postgres-cutover.md).

### What is *not* in scope

| Item | Why deferred |
|---|---|
| Step 7 — staged production cutover (read-shadow → dual-write → switch → single-write over 14 days) | Operational, not code. The codebase supports a hard cutover; the staged variant requires `DATABASE_DUAL_WRITE` / `DATABASE_READ_FROM` flags + a `scripts/read_shadow.py` worker. Skip if you're OK with a maintenance window. |
| Step 9 — cleanup (remove `aiomysql`, drop the MySQL branch in `connection.py`, remove dual-write flag) | Depends on Step 7 + 14-day decommission window. |
| `BaseRepository._transaction` Postgres path | Currently `NotImplementedError`; 3 callers (`project_member_repo`, `user_github_installations_repo`) keep using the MySQL transaction path. Wire up asyncpg transactions in Phase 0b. |
| RLS policies on existing tables | Phase 0a installs the scaffolding only. Pre-entity tables (`users`, `projects`, `chats`, `conversations`) get RLS in a focused follow-up after Phase 0b's entity-graph tables prove the pattern. |

## Verification matrix

Local end-to-end run on `pgvector/pgvector:pg16`:

| Check | Result |
|---|---|
| `alembic upgrade head` against MySQL — 27 migrations | ✓ |
| `alembic upgrade head` against Postgres — 27 migrations | ✓ |
| `alembic downgrade base` against Postgres | ✓ clean reverse |
| `vector` 0.8.2 + `pg_trgm` 1.6 extensions installed | ✓ |
| 5 `BEFORE UPDATE` triggers replace `ON UPDATE CURRENT_TIMESTAMP` | ✓ |
| `tool_calls`, `attachments` columns are JSONB on Postgres | ✓ |
| `role`, `status` named ENUM types on Postgres | ✓ |
| Live `ON CONFLICT … DO UPDATE` upsert via `sql_dialect.upsert_sql` | ✓ |
| Seed users (3 rows) materialize via `INSERT … ON CONFLICT DO NOTHING` | ✓ |
| Full pytest against MySQL: 2510 pass, 8 skip, 4 fail (all pre-existing on `main`) | ✓ |
| 139 Phase 0a-specific tests | ✓ |
| `bun test` in auth-server — 8 pass | ✓ |
| Auth-server boots against Postgres URL and creates `verification` table | ✓ |

The 4 pre-existing test failures (`test_get_empty` flake + 3 GitNexus index-missing tests) were verified against `origin/main` to confirm they're not regressions.

## Cross-references

- [Railway cutover runbook](./railway-postgres-cutover.md) — operational steps for the production flip.
- [Phase 0a plan](../.context/attachments/pasted_text_2026-05-09_23-10-56.txt) — the design doc this work implements.
- [Agent E2E testing](./agent-e2e-testing.md) — UI smoke harness; relevant because Better Auth lives on the same auth-server that flips dialect here.
