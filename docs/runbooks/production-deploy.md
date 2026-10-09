---
doc_id: runbooks.production-deploy
title: "Runbook — Production Deploy"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for releasing neura-api, neura-frontend, neura-worker, and neura-auth to Railway production via the Infisical-fronted deploy pipeline.
machine_summary: Production deploy runbook covering pre-flight gates, scripts/deploy-production.sh, Railway service-by-service redeploy, Alembic migration ordering, Infisical sync, MCP/health verification, and SEV-1/2/3 escalation triggers.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- railway
- infisical
- ops
- database
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.production-rollback
  - runbooks.infisical-railway-sync
  - runbooks.migration-rollback
  - runbooks.smoke-mcp-tools
disclosure_group: procedure
source_paths:
  md: docs/runbooks/production-deploy.md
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
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul — 4-section template with three failure flavors (image/build, migration, healthcheck) and concrete recovery steps.
  content_changed: true
  reviewers: []
  related_pr: null
order: 10
summary: Runbook for releasing neura-api, neura-frontend, neura-worker, and neura-auth to Railway production via the Infisical-fronted deploy pipeline.
---

# Runbook — Production Deploy

## Scope

Covers a routine production release of Neura's four Railway services
(`neura-api`, `neura-worker`, `neura-frontend`, `neura-auth`) from the
`main` branch. This is the **only** sanctioned path to production — local
`railway up` from a feature branch, hand-edited Railway variables, and
direct Postgres schema edits are out of scope and explicitly prohibited
by [`deploy-production.sh`][deploy-script].

This runbook does **not** cover preview environments (see
[`railway-preview-envs`][preview-envs]), preview Postgres seeding
([`railway-preview-postgres-seeding`][preview-seed]), or the
agent-deploy slot path (see `scripts/agent-deploy.sh`). It assumes
Postgres is already provisioned per
[`railway-postgres-cutover`][postgres-cutover].

## Alert / signal

The API container runs main-DB migrations before Uvicorn and, when
`TELEMETRY_DATABASE_URL` is set, telemetry migrations afterward. Either
migration failure or timeout must stop startup; a healthy HTTP process is
not proof that migrations succeeded. `NEURA_SKIP_ALEMBIC=1` and
`NEURA_SKIP_DB_LIFESPAN=1` intentionally bypass both migration steps and
must not be used to hide a failed production migration.

Before publishing a migration change, verify that the main tree has one
head with `uv run alembic -c src/neura/db/migrations/alembic.ini heads`.
If independently merged branches introduce sibling heads, add a no-op
merge revision rather than rewriting applied migrations. Validate upgrades
from each branch on disposable local databases before an authorized deploy.

A deploy is **triggered**, not paged. Reach for this runbook when:

* A PR has merged to `main` and the merge author wants to ship the change.
* Railway shows a service in `FAILED` or `CRASHED` state after a deploy
  push — confirm via:
  ```bash
  railway status --service neura-api
  ```
  If a recent deploy is the cause, this runbook covers the recovery
  flavors. If the failure is unrelated to deploy (Postgres outage, R2
  outage), route to the appropriate runbook.
* The deploy script aborts with `lint`, `pytest`, or `alembic` errors.

Operator-side signals to confirm a deploy is healthy:

* `curl -fsS https://api.neura.abhirupghosh.com/health` returns `{"status":"ok"}`.
* `curl -fsS https://neura.abhirupghosh.com/health` returns `200 ok` (Next.js
  static route at `frontend/src/app/health/route.ts`).
* `railway logs --service neura-api 2>&1 | tail -50` shows
  `lifespan.db_connected` (or `lifespan.db_skipped` only in preview envs)
  but **no** `lifespan.db_failed`.

## Severity

* **SEV-3** — deploy succeeds but a non-critical surface is degraded
  (e.g. Langfuse tracing offline, one MCP server returns `degraded`).
  Roll forward with a hotfix; do not roll back.
* **SEV-2** — deploy succeeds for some services but `neura-api` or
  `neura-auth` health is failing, or Greptile/Linear/Slack webhooks are
  500ing in production logs. Customer impact is limited to one surface.
  Run [`production-rollback`][rollback] for the failing service.
* **SEV-1** — `neura-api` or `neura-auth` fully down (healthchecks
  failing on every restart attempt), or a destructive Alembic migration
  partially applied and Postgres is in an inconsistent state. Page
  on-call, freeze further deploys, and run
  [`migration-rollback`][migration-rollback] + `production-rollback`
  in parallel.

## Cause: image build / lint / test failure

**Diagnosis.** `scripts/deploy-production.sh` aborts before pushing to
Railway. Look at where it stopped:

```bash
./scripts/deploy-production.sh 2>&1 | tail -30
```

The script gates are ordered: branch check → working tree → `uv sync` →
`ruff check src tests` → `pytest tests/ -x -q` → frontend `bun run
build` → `alembic upgrade head` → service restart → health probe. The
last visible heading tells you which gate fired.

If the failure is on Railway-side (image build fails inside the
Dockerfile), confirm via:

```bash
railway logs --service neura-api --build 2>&1 | tail -60
```

**Recovery.**

1. **Fix forward in a new PR.** Do not bypass the gate by editing
   `deploy-production.sh`. Ruff/pytest failures are merge gates for a
   reason; re-running won't fix them.
2. **Re-merge to `main`** once the fix PR lands and CI is green.
3. **Re-run the deploy script** from a clean `main` checkout:
   ```bash
   git checkout main
   git pull origin main
   ./scripts/deploy-production.sh
   ```
4. **If the image still won't build after a clean rebuild**, suspect a
   Dockerfile or `pyproject.toml` regression. Run the same build
   locally:
   ```bash
   docker build -f Dockerfile -t neura-api-local .
   ```
   The local build mirrors Railway's `DOCKERFILE` builder — failure
   here means the regression is in the repo, not Railway.

## Cause: Alembic migration fails mid-deploy

**Diagnosis.** The deploy script runs `alembic upgrade head` against
production Postgres. If a migration partially applies and exits with a
SQL error, the script aborts and Postgres can be left in an
intermediate revision state. Confirm via:

```sql
-- Connect to production via railway shell or
-- DATABASE_PUBLIC_URL psql; do NOT edit through the Railway data
-- editor.
SET LOCAL app.current_tenant_id = '<your-org-uuid>';
SELECT version_num FROM alembic_version;
```

Compare to the expected head:

```bash
uv run alembic -c src/neura/db/migrations/alembic.ini heads
```

If `alembic_version.version_num` is **not** the expected head and **not**
the previous deploy's revision, you are mid-migration. Treat as SEV-1.

**Recovery.**

1. **Stop further deploys.** Comment "DEPLOY FREEZE" in
   `#eng-deploys` Slack and pause any in-flight Railway deploys via
   the dashboard.
2. **Route to** [`migration-rollback`][migration-rollback]. The decision
   tree there covers whether the failed migration is forward-fixable
   (most common) or requires a `downgrade -1` step.
3. **Once Postgres is back to a known revision**, return here and
   re-run `./scripts/deploy-production.sh`.

Do **not** attempt to manually run the failing migration SQL through
the Railway data editor. Alembic owns `alembic_version`; out-of-band
DDL leaves `version_num` lying.

## Cause: healthcheck fails after deploy (services restart-loop)

**Diagnosis.** Railway's `[deploy] healthcheckPath = "/health"` config
(see [`railway.toml`][railway-toml]) has a 300-second window and 5-retry
budget. If `neura-api` never returns 200 in that window, Railway marks
the deploy `CRASHED` and rolls back to the previous image.

Common causes:

* **Missing env var** — `Settings()` validation fails at startup.
  Tail logs:
  ```bash
  railway logs --service neura-api 2>&1 | grep -i "pydantic\|ValidationError\|missing" | tail -20
  ```
* **Postgres unreachable from the new image** — the new image has a
  `DATABASE_URL` that the previous image didn't. Look for
  `lifespan.db_failed` in logs.
* **Volume permission failure** — `docker-entrypoint.sh` logs
  `volume_chown failed`. The Railway volume mount root isn't writable
  by `uid 1000`.
* **Frontend `/health` route regression** — `frontend/src/app/health/route.ts`
  was edited and now does async work (or a backend proxy) that exceeds
  300s.

**Recovery.**

1. **Confirm which service is unhealthy.** Each service's
   `/health` is independent — only act on the one that's failing.
   ```bash
   for svc in neura-api neura-frontend neura-worker neura-auth; do
     railway status --service "$svc"
   done
   ```
2. **For missing env vars**: run a Infisical → Railway sync per
   [`infisical-railway-sync`][infisical-sync] **first**, since the
   missing key may already be in Infisical `prod`. Then redeploy that
   service:
   ```bash
   railway up --service neura-api
   ```
3. **For Postgres unreachability**: smoke-test the connection from
   the new image's env via:
   ```bash
   railway run --service neura-api uv run python -c \
     "import asyncio, asyncpg, os; \
      asyncio.run(asyncpg.connect(os.environ['DATABASE_URL'].replace('+asyncpg', ''), ssl='require').close())"
   ```
   If this fails, route to [`railway-postgres-cutover`][postgres-cutover]
   §9 (Recovery Rules).
4. **For volume permission failures**: re-deploy with
   `NEURA_RECURSIVE_VOLUME_CHOWN=1` set on the offending service for
   one boot, then unset. See [`docker-entrypoint.sh`][docker-entrypoint]
   for why this is bounded.
5. **For frontend `/health` regression**: revert the
   `frontend/src/app/health/route.ts` change in a hotfix PR and
   re-deploy. The route must remain a trivial `200 OK` with no async
   work.
6. **If three restart cycles fail in a row**, run
   [`production-rollback`][rollback] for that service. Do not let
   Railway burn through the `restartPolicyMaxRetries = 5` budget — the
   sixth crash leaves the service in `CRASHED` with no auto-recovery.

## Escalation

* **SEV-1 trigger**: any of `neura-api`, `neura-auth`, or production
  Postgres unhealthy for >5 minutes, or `alembic_version.version_num`
  lying between two heads → page on-call (Abhirup) via Slack DM and
  the `#eng-incidents` channel.
* **SEV-2 trigger**: one non-critical service (`neura-worker`,
  `neura-frontend`) crash-looping while `neura-api` is healthy → DM
  the merge author of the last PR; they own the rollback decision.
* **Code ownership**:
  * Deploy script — `platform` team, see
    [`scripts/deploy-production.sh`][deploy-script].
  * Railway config — `platform` team, see
    [`railway.toml`][railway-toml] and
    [`Dockerfile`][dockerfile].
  * Alembic migrations — owned by the PR author who introduced the
    migration. Check `git blame src/neura/db/migrations/versions/<NNN>_*.py`.
* **Past incidents / linked work**:
  * `NEURA-539` — original lifespan-handler outage.
  * `NEURA-562` — preview-env degraded boot
    (`NEURA_SKIP_DB_LIFESPAN`); informs the healthcheck flavor above.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[deploy-script]: ../../scripts/deploy-production.sh
[docker-entrypoint]: ../../scripts/docker-entrypoint.sh
[dockerfile]: ../../Dockerfile
[railway-toml]: ../../railway.toml
[postgres-cutover]: railway-postgres-cutover.md
[preview-envs]: railway-preview-envs.md
[preview-seed]: railway-preview-postgres-seeding.md
[rollback]: production-rollback.md
[migration-rollback]: migration-rollback.md
[infisical-sync]: infisical-railway-sync.md
