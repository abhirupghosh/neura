# Railway Postgres Cutover Runbook

Operational runbook for swapping the Railway production deploy from MySQL to Postgres + pgvector. Pairs with the [Phase 0a cutover plan](../.context/attachments/pasted_text_2026-05-09_23-10-56.txt).

## Prerequisites

- All four Phase 0a code PRs merged to `main` (#66, #67, #68, plus the SSL/runbook PR this doc lives in).
- Railway CLI installed locally: `npm install -g @railway/cli`; authenticated via `railway login`.
- Production MySQL plugin remains running through cutover — do **not** detach until Day 14.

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

Keep the existing `MYSQL_*` variables in place during the cutover window — they're harmless when `DATABASE_DIALECT=postgres` and let you flip back instantly if something breaks.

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
2. Sign in as `abhirup.ghosh@abhirupghosh.com` via the production frontend → land on a project → open a chat → send one message. Watch the backend logs for any `LAST_INSERT_ID` / `ON DUPLICATE KEY` errors (none expected — the dialect-aware repos cover both).
3. Trigger one Slack/Linear/GitHub webhook each → confirm the corresponding row hits Postgres.

## 8. Capture perf baseline + post-cutover comparison

Pre-cutover (still on MySQL — env still `DATABASE_DIALECT=mysql`):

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

## 9. Rollback

| If… | Roll back via |
|---|---|
| Migrations fail mid-apply | `railway run --service backend uv run alembic downgrade -1`, fix migration on a PR, redeploy |
| Backend errors after `DATABASE_DIALECT=postgres` flip | Set `DATABASE_DIALECT=mysql` on backend + worker; redeploy. MySQL is still the source of truth (Postgres just got writes during the test window if dual-write was enabled). |
| Better Auth sign-in broken | Set `AUTH_DATABASE_URL=mysql://...` on auth-server, restart. Better Auth's MySQL tables still exist. |
| Perf gate (`test_spike_postgres_perf`) fires | Investigate slow endpoints via Railway query logs; rollback as above; iterate on indexes or query plans on a follow-up PR before re-attempting cutover. |

**Hard rule:** do not delete the MySQL plugin or detach the volume until the post-cutover window has closed (≥7 days of green production on Postgres). Step 9 of the [main cutover plan](../.context/attachments/pasted_text_2026-05-09_23-10-56.txt) handles decommissioning.

## 10. Decommission (Day 14+)

Only after the perf gate has been green for a full week and no rollback has been required:

1. Take a final MySQL snapshot via Railway's plugin UI → **Backups** → **Create snapshot**.
2. Download the snapshot to S3 archive (`aws s3 cp <snapshot> s3://neura-archive/mysql-final-<date>.sql.gz`).
3. Delete the MySQL plugin from Railway.
4. Open a cleanup PR (Step 9 of the cutover plan): remove `aiomysql` from `pyproject.toml`, drop the `_create_pool_mysql` branch in `connection.py`, drop the dual-write helpers if they were ever added.
