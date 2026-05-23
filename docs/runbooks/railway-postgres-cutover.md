---
doc_id: runbooks.railway-postgres-cutover
title: Railway Postgres Cutover Runbook
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Current Railway runbook for operating Neura on Postgres and pgvector, including backend, worker, auth-server, migration, smoke-test, recovery, and MySQL cleanup gates.
machine_summary: Railway Postgres runbook for Neura covering pgvector provisioning, DATABASE_URL and POSTGRES_SSL wiring, asyncpg Alembic migrations, Better Auth pg Pool setup, seed users, smoke tests, perf checks, recovery, and MySQL service deletion gates.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- postgres-cutover
- railway
- database
- auth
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
  - initiative.postgres-cutover-changelog
disclosure_group: procedure
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Phase 2 polish - normalized disclosure_group to procedure and deduplicated changelog entries from Phase 1 migration.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012).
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
  summary: Rewrote the runbook against current Postgres-only backend and auth-server code, clarified SSL/env variable handling, and tightened recovery and MySQL cleanup gates.
  content_changed: true
  reviewers: []
  related_pr: null
order: 40
summary: Current Railway runbook for operating Neura on Postgres and pgvector, including service env vars, migrations, smoke tests, recovery, and cleanup gates.
source_paths:
  md: docs/runbooks/railway-postgres-cutover.md
  html: docs/runbooks/railway-postgres-cutover.html
---

# Railway Postgres Cutover Runbook

## Scope

Operational runbook for Neura's Railway Postgres and pgvector deployment.

Current status: Postgres is the application source of truth. MySQL rollback is
not a supported recovery path. If production breaks, roll forward, revert the
application deploy while keeping Postgres, or restore from a Postgres backup.

## Severity

* **SEV-3** — perf regression or single migration failure; investigate and forward-fix.
* **SEV-2** — backend cannot connect to Postgres, auth sign-in fails, or app SQL errors after deploy. Route to "Recovery Rules" table in §9 and to [`production-rollback`](production-rollback.md).
* **SEV-1** — Postgres unavailable AND no recent backup, OR `DATABASE_URL` accidentally pointed at MySQL or a wrong cluster. Page on-call; freeze deploys.

## Preconditions

- Railway CLI is installed and authenticated with production access.
- Current Postgres backup or snapshot access has been verified.
- The target Postgres service supports the `vector` and `pg_trgm` extensions,
  or the fallback `pgvector/pgvector:pg16` image is available.
- Backend and worker services can receive `DATABASE_URL` or the equivalent
  `POSTGRES_*` variables.
- Auth-server can receive its own Postgres `DATABASE_URL`.

## 1. Verify or Provision Postgres

Preferred path: Railway managed PostgreSQL plugin.

1. Railway dashboard: project, New, Database, PostgreSQL.
2. Wait for the plugin to expose `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`,
   `PGDATABASE`, and `DATABASE_URL`.
3. In the plugin SQL editor, run:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
```

Fallback path: deploy `pgvector/pgvector:pg16` as a Railway service with a
volume mounted at `/var/lib/postgresql/data`.

```text
POSTGRES_USER=neura
POSTGRES_PASSWORD=<generate>
POSTGRES_DB=neura
PGDATA=/var/lib/postgresql/data/pgdata
```

If using the fallback image, record the exact service name and connection
variables because Railway will not create the same plugin-style references for
you.

## 2. Wire Backend and Worker

Set these variables on both backend and worker services:

```bash
DATABASE_URL=postgresql+asyncpg://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?ssl=require
DATABASE_DIALECT=postgres
```

`DATABASE_DIALECT` is optional in current code, but if present it must be
`postgres`. Any other value fails settings validation.

The backend runtime and Alembic both understand `ssl` and `sslmode` URL query
params. You can also set:

```bash
POSTGRES_SSL=require
```

Resolution order is explicit `POSTGRES_SSL`, then URL `ssl` or `sslmode`, then
automatic `require` for non-localhost hosts. Local Docker Postgres should not
set SSL.

## 3. Wire Auth Server

Set this on auth-server:

```bash
DATABASE_URL=postgres://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?sslmode=require
```

Do not set `AUTH_DATABASE_URL`. The auth-server code reads `DATABASE_URL`
exclusively. `auth-server/src/auth.ts` rejects non-Postgres URLs and constructs
a node-postgres `pg.Pool`.

Auth-server also honors `POSTGRES_SSL` or `NODE_POSTGRES_SSL`. For Railway,
`sslmode=require` or `POSTGRES_SSL=require` maps to node-postgres SSL with
certificate verification disabled, which matches Railway's common certificate
setup.

## 4. Run Backend Migrations

Run migrations once from the backend service context:

```bash
railway run --service backend uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head
```

Expected behavior:

- Alembic rejects MySQL URLs.
- Supported Postgres schemes normalize to `postgresql+asyncpg://`.
- SSL query params are passed through asyncpg `connect_args`.
- Migration `027` installs `vector` and `pg_trgm`.
- Migration `029` enables and forces RLS for org-brain tables.

If a migration fails, do not patch the database by hand in Railway. Reproduce,
fix in a PR, and redeploy. If a partially applied revision must be unwound, use
an Alembic downgrade only after confirming the failing revision and database
state.

## 5. Run Better Auth Migration

Run Better Auth's migration against the same Postgres database:

```bash
railway run --service auth-server bun x auth@latest migrate
```

The auth-server startup code also ensures the magic-link `verification` table
exists with Postgres DDL, but the Better Auth migration remains responsible for
the full Better Auth schema.

Expected auth tables include:

- `user`
- `session`
- `account`
- `verification`

## 6. Re-seed Admin Users

Run the seed script from the backend service context:

```bash
railway run --service backend uv run python scripts/seed_users.py
```

This creates or updates the default Neura accounts used by local and
production operations.

## 7. Smoke Test

Run a connection smoke from the backend service context:

```bash
railway run --service backend uv run python -c "import asyncio, asyncpg, os; asyncio.run(asyncpg.connect(os.environ['DATABASE_URL'].replace('+asyncpg', ''), ssl='require').close())"
```

Then verify application behavior:

1. Backend `/health` is green.
2. Auth-server `/health` is green.
3. Production frontend sign-in succeeds for a known Neura account.
4. Opening a project and sending one chat message succeeds.
5. At least one Slack, Linear, or GitHub webhook path writes expected Postgres
   rows.
6. Backend logs do not show SQL syntax errors such as `ON DUPLICATE KEY`,
   `LAST_INSERT_ID`, or unsupported MySQL functions.

## 8. Performance Check

If a current Postgres measurement exists, compare it with the historical MySQL
fixture:

```bash
POSTGRES_PERF_CURRENT=/tmp/postgres_perf_current.json uv run pytest tests/test_spike_postgres_perf.py -v
```

Do not switch production back to MySQL to regenerate the historical baseline.
If the perf gate fails, investigate Postgres query plans and add indexes or
query fixes in a PR.

## 9. Recovery Rules

| Failure | Recovery path |
|---|---|
| Backend cannot connect | Fix `DATABASE_URL`, `POSTGRES_*`, or `POSTGRES_SSL`; verify with a backend `asyncpg.connect` smoke. |
| Alembic fails | Stop, inspect the failing revision, reproduce locally or in staging, fix in a PR. Use downgrade only with a known revision boundary. |
| Auth sign-in fails | Keep auth-server on Postgres. Revert auth-server deploy or restore affected auth tables from a Postgres backup. |
| App SQL errors after deploy | Revert app deploy or roll forward with SQL fixes while keeping `DATABASE_DIALECT=postgres`. |
| Perf regression | Keep Postgres. Use query logs and tests to add indexes or query rewrites. |

Hard rule: do not set `DATABASE_DIALECT=mysql`, point any service at a MySQL
URL, or use `AUTH_DATABASE_URL` as an alias.

## 10. MySQL Cleanup Gate

Before deleting any old Railway MySQL service or volume, collect fresh evidence:

1. `railway whoami --json` succeeds for an account with production access.
2. `railway service list --project <project-id> --environment <environment-id> --json`
   identifies the exact production MySQL service ID or name.
3. `railway variable list` for each active app service shows Postgres URLs and
   no MySQL references. Do not print raw secret values in handoff notes.
4. `railway volume list --json` from the linked production context identifies
   the exact MySQL volume ID or name.
5. A Railway-scoped Postgres smoke from `neura-api` connects to `DATABASE_URL`
   and returns `select 1`.
6. Public health checks for API, worker, and auth are green immediately before
   deletion.

Only after exact production resource IDs are recorded:

```bash
railway service delete --project <project-id> --environment <environment-id> --service <mysql-service-id> --yes --json
railway link --project <project-id> --environment <environment-id>
railway volume delete --volume <mysql-volume-id> --yes --json
```

After deletion, read back service and volume lists and repeat public health
checks. If Railway CLI authentication or production context is unavailable,
stop at audit. Do not infer resource IDs from preview environments, deployment
status URLs, or stale notes.

## Escalation

* **SEV-1 trigger**: Postgres unavailable AND no recent backup, OR DDL drift confirmed (`scripts/smoke-mcp-tools.py` returning `UndefinedColumnError`). Page Abhirup; freeze deploys.
* **SEV-2 trigger**: backend cannot connect or auth sign-in fails. Route to [`production-rollback`](production-rollback.md) "bad code, no schema change" flavor unless the issue is migration-driven, in which case route to [`migration-rollback`](migration-rollback.md).
* **Code ownership**: Railway Postgres plugin + DSN parsing owned by `platform`. Auth-server Postgres wiring owned by `database` agent (`src/neura/db/`).
* **Past incidents / linked work**: the original MySQL → Postgres cutover lives in this repo's git history; this runbook is the surviving operational form.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Phase 2 polish — added Scope/Severity/Escalation wrappers, deduplicated changelog entries. |
| 2026-05-20 | codex | Rewrote against current Postgres-only backend + auth-server code, clarified SSL/env handling, tightened recovery and MySQL cleanup gates. |
