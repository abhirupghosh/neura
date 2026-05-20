---
doc_id: runbook.railway-postgres-cutover
title: Railway Postgres Cutover Runbook
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Operational runbook for the completed Railway production swap from
  MySQL to Postgres plus pgvector, including environment wiring and recovery guidance.
machine_summary: Railway Postgres cutover runbook covering provisioning, backend and
  auth-server env vars, migrations, seed users, smoke tests, perf checks, recovery,
  and decommissioning.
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
  - initiative.postgres-cutover-changelog
disclosure_group: runbooks
source_paths:
  md: docs/railway-postgres-cutover.md
  html: docs/railway-postgres-cutover.html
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
order: 40
summary: Operational runbook for the completed Railway production swap from MySQL
  to Postgres plus pgvector, including environment wiring and recovery guidance.
---

# Railway Postgres Cutover Runbook

Operational runbook for the completed Railway production swap from MySQL to Postgres + pgvector. Pairs with the [Phase 0a cutover plan](../.context/attachments/pasted_text_2026-05-09_23-10-56.txt).

> **Current status:** MySQL rollback is no longer valid after the Postgres-only patch. Treat older MySQL rollback/decommission instructions in historical PR docs as stale. Operators should keep Postgres as the source of truth, roll forward with a fix, or restore a Postgres backup/snapshot.

## Prerequisites

- All four Phase 0a code PRs merged to `main` (#66, #67, #68, plus the SSL/runbook PR this doc lives in).
- Railway CLI installed locally: `npm install -g @railway/cli`; authenticated via `railway login`.
- Access to current Postgres backups/snapshots has been verified.

## 1. Provision Postgres on Railway

**Path A — managed plugin (preferred):**

1. Railway dashboard → project → **+ New** → **Database** → **PostgreSQL**.
2. Wait for provisioning. Railway auto-creates env vars `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`, `DATABASE_URL` and exposes them to linked services as `${{Postgres.PGHOST}}` etc.
3. Open the Postgres plugin → **Data** → SQL editor and run:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   CREATE EXTENSION IF NOT EXISTS pg_trgm;
   ```
   If `vector` errors with "extension is not available", switch to Path B.

**Path B — pgvector image (fallback):**

1. Railway → **+ New** → **Empty Service** → **Deploy from Docker image** → `pgvector/pgvector:pg16`.
2. Set service env vars:
   ```
   POSTGRES_USER=neura
   POSTGRES_PASSWORD=<generate>
   POSTGRES_DB=neura
   PGDATA=/var/lib/postgresql/data/pgdata
   ```
3. Mount a volume at `/var/lib/postgresql/data` (Railway → service → Volumes).
4. Expose port `5432`.
5. Wire up the service-reference variables manually (Railway doesn't auto-emit `${{...}}` references for non-plugin services): set `${{Postgres.PGHOST}}` → service hostname, etc.

## 2. Wire backend + worker env vars

On both `backend` and `worker` services, set:

```bash
DATABASE_URL=postgresql+asyncpg://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?ssl=require
DATABASE_DIALECT=postgres
```

Remove stale `MYSQL_*` variables from active services when convenient. They are ignored by the Postgres-only runtime and must not be used as a rollback path.

The asyncpg pool reads `?ssl=require` from the URL automatically (see `Settings.postgres_ssl_mode`), but you can also set `POSTGRES_SSL=require` as an explicit override if you prefer.

## 3. Wire auth-server env vars

On the `auth-server` service:

```bash
DATABASE_URL=postgres://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?sslmode=require
```

`auth.ts` and `index.ts` read `process.env.DATABASE_URL` exclusively — do **not** set `AUTH_DATABASE_URL` or any other alias; it will be silently ignored.

Note the schemes: backend uses `postgresql+asyncpg://...?ssl=require` (asyncpg), auth-server uses `postgres://...?sslmode=require` (node-postgres). Both libraries reject Railway's TLS otherwise.

## 4. Run migrations once

From your laptop, against the new Postgres:

```bash
railway run --service backend uv run alembic upgrade head
```

Verifies all 27 migrations apply. If something fails, fix on a follow-up PR — **do not** edit the migrations directly on Railway.

## 5. Run Better Auth migration once

```bash
railway run --service auth-server bun x auth@latest migrate
```

Creates the `user`, `session`, `account`, `verification` tables on Postgres.

## 6. Re-seed admin users

```bash
railway run --service backend uv run python scripts/seed_users.py
```

Creates the three default seed accounts (`abhirup.ghosh@`, `test@`, `agent@`) with their bcrypt password hashes on Postgres.

## 7. Smoke-test

1. `railway run --service backend uv run python -c "import asyncio, asyncpg, os; \
   asyncio.run(asyncpg.connect(os.environ['DATABASE_URL'].replace('+asyncpg', ''), ssl='require').close())"` — connection round-trip.
2. Sign in as `abhirup.ghosh@abhirupghosh.com` via the production frontend → land on a project → open a chat → send one message. Watch the backend logs for any `LAST_INSERT_ID` / `ON DUPLICATE KEY` errors (none expected in the Postgres-only runtime).
3. Trigger one Slack/Linear/GitHub webhook each → confirm the corresponding row hits Postgres.

## 8. Capture perf baseline + post-cutover comparison

Historical note: the original cutover captured a MySQL baseline before the flip. Do not change production back to MySQL to regenerate it.

```bash
uv run python scripts/perf_baseline.py \
  --base-url https://neura-backend.up.railway.app \
  --auth-cookie better-auth.session_token=<session> \
  --ids project_id=...,chat_id=... \
  --iterations 30 \
  --output tests/fixtures/mysql_perf_baseline.json

git add tests/fixtures/mysql_perf_baseline.json && git commit -m "perf: capture MySQL pre-cutover baseline" && git push
```

Post-cutover (after flipping `DATABASE_DIALECT=postgres`):

```bash
uv run python scripts/perf_baseline.py \
  --base-url https://neura-backend.up.railway.app \
  --auth-cookie better-auth.session_token=<session> \
  --ids project_id=...,chat_id=... \
  --iterations 30 \
  --output /tmp/postgres_perf_current.json

POSTGRES_PERF_CURRENT=/tmp/postgres_perf_current.json uv run pytest tests/test_spike_postgres_perf.py -v
```

The test fails if any endpoint's Postgres p95 exceeds 110% of the MySQL baseline.

## 9. Recovery

MySQL rollback is not supported after the Postgres-only removal. Use these recovery paths instead:

| If... | Recover via |
|---|---|
| Migrations fail mid-apply | `railway run --service backend uv run alembic downgrade -1`, fix migration on a PR, redeploy |
| Backend errors after deploy | Revert the app deploy or roll forward with a fix while keeping `DATABASE_DIALECT=postgres`; verify Postgres health before re-enabling traffic. |
| Better Auth sign-in broken | Keep `DATABASE_URL=postgres://...` on auth-server, revert the auth-server deploy or restore the affected Postgres auth tables from backup. |
| Perf gate (`test_spike_postgres_perf`) fires | Investigate slow endpoints via Railway query logs; add indexes/query fixes on a follow-up PR; do not switch services to MySQL. |

**Hard rule:** do not set `DATABASE_DIALECT=mysql`, `DATABASE_URL=mysql://...`, or `AUTH_DATABASE_URL=mysql://...` as an operational recovery step.

## 10. Historical MySQL Decommission

The original decommission window has passed. The following steps are historical only and must not be used as a live rollback procedure:

1. Take a final MySQL snapshot via Railway's plugin UI → **Backups** → **Create snapshot**.
2. Download the snapshot to S3 archive (`aws s3 cp <snapshot> s3://neura-archive/mysql-final-<date>.sql.gz`).
3. Delete the MySQL plugin from Railway.
4. Open a cleanup PR (Step 9 of the cutover plan): remove `aiomysql` from `pyproject.toml`, drop the `_create_pool_mysql` branch in `connection.py`, drop the dual-write helpers if they were ever added.

## 11. Current MySQL Cleanup Gate

The remaining cleanup is production infrastructure only. Do not delete any
Railway database service or volume until all of these checks have current
evidence:

1. `railway whoami --json` succeeds for an account with production access.
2. `railway service list --project <project-id> --environment <environment-id> --json`
   identifies the exact production MySQL service ID or name.
3. `railway variable list` for each active app service shows Postgres URLs and
   no MySQL references. Do not print raw secret values in handoff notes.
4. `railway volume list --json` has been run from the linked production context
   and identifies the exact MySQL volume ID or name.
5. A Railway-scoped Postgres smoke, run from `neura-api`, connects to
   `DATABASE_URL` and returns `select 1`.
6. Public `/health` checks for API, worker, and auth are green immediately
   before deletion.

Only after the exact production MySQL service and volume have been recorded:

```bash
railway service delete --project <project-id> --environment <environment-id> --service <mysql-service-id> --yes --json
railway link --project <project-id> --environment <environment-id>
railway volume delete --volume <mysql-volume-id> --yes --json
```

After deletion, read back the service and volume lists and repeat the public
health checks. If Railway CLI authentication is unavailable, stop at the audit
step; do not infer resource IDs from preview environments, deployment status
URLs, or stale notes.
