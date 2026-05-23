---
doc_id: runbooks.railway-preview-envs
title: "Runbook \u2014 Railway PR Preview Environments"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Runbook for Railway PR preview environments \u2014 degraded-mode boot, /health, NEURA_SKIP_DB_LIFESPAN, what works and what does not."
machine_summary: "Runbook for Railway PR preview environments \u2014 degraded-mode boot, /health, NEURA_SKIP_DB_LIFESPAN, what works and what does not."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- ops
- railway
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: procedure
source_paths:
  md: docs/runbooks/railway-preview-envs.md
  html: docs/runbooks/railway-preview-envs.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
---

# Railway PR Preview Environments

> **Status (NEURA-562, May 2026):** Preview envs are configured for **degraded-mode boot** — they come up without a Postgres connection. DB-touching endpoints return `external/db_not_configured`; everything else (frontend rendering, static routes, `/health`) works. Use previews for "did the build break?" and frontend smoke tests, not for full integration tests.

## What a preview env is

Every PR opened against `main` triggers Railway to spin up an **ephemeral environment** named `neura-pr-<N>` that contains the same services as production:

- `neura-api` (Python / FastAPI)
- `neura-frontend` (Next.js standalone)
- `neura-worker` (background queue runner)

The env is duplicated from production's settings and env-vars, with one exception: **Postgres and Redis are NOT spun up per preview.** Railway's PR-env template only copies *service definitions* that are part of the project's own Docker/Nixpacks build. Managed databases stay in the prod environment only.

This is the root cause behind every "neura-api FAILURE" check on a PR — see NEURA-562 for the full archaeology.

## What works in a preview env

| Service | Works | Notes |
|---|---|---|
| `neura-api` `/health` | Yes | Returns `{"status": "ok"}` immediately, no DB touch |
| `neura-api` non-DB routes | Yes | Anything that doesn't dereference `ctx.db_pool` |
| `neura-api` DB-touching routes | **No** | Return `external/db_not_configured` — they guard on `db_pool is None` |
| `neura-frontend` build | Yes | Next.js standalone build runs end-to-end |
| `neura-frontend` `/health` | Yes | `frontend/src/app/health/route.ts` — returns 200 OK, no backend proxy |
| `neura-frontend` SSR/RSC pages that call API | Partial | Calls to `/api/...` proxy to `BACKEND_URL`; routes that need DB will see 503 |
| MCP servers (`/mcp/design-system`, etc.) | **No** | Need the design-system Postgres |
| Slack / Linear / GitHub webhooks | **No** | Need DB for token storage |

## The fix (NEURA-562)

Two independent root causes, two independent fixes:

### 1. `neura-api` — `NEURA_SKIP_DB_LIFESPAN`

Set `NEURA_SKIP_DB_LIFESPAN=1` on every PR preview env. The startup handler in `src/neura/main.py` short-circuits before calling `asyncpg.create_pool`, the FastAPI lifespan completes, `/health` answers 200, and Railway marks the deploy healthy.

DB-dependent routes still need `ctx.db_pool` to be non-None to function — they all already guard for that and return `external/db_not_configured` or `RuntimeError("Database pool not connected")` from the repository layer.

### 2. `neura-frontend` — explicit `/health` route

`frontend/src/app/health/route.ts` returns `200 "ok"` — no DB, no backend proxy, no async work. Railway's healthcheck loop has a 60-second window; a trivial static response means we never time out.

### Why not per-preview Postgres?

Per-preview Postgres ("ephemeral service replication" in Railway's docs) is the highest-fidelity option but adds ~$5/month per active preview and ~30s to preview spin-up time. Most PRs don't need DB validation at preview time — local `pytest` and CI's MySQL-backed integration suite already cover that path. We can revisit if we start landing more PRs whose changes only manifest at the DB layer.

### Why not use prod DB from previews?

Pointing `DATABASE_URL` at the prod public hostname is the cheapest fix but means any PR that introduces a destructive migration, a test that writes rows, or an agent that loops on `INSERT` would touch prod data. Hard veto.

## How to set up a new preview env manually

```bash
# Link the Railway CLI to the PR env (Railway auto-creates one when the PR opens):
railway link --project neura --environment neura-pr-<N>

# Set the skip-DB flag on every service in the env:
railway variables --service neura-api set NEURA_SKIP_DB_LIFESPAN=1
railway variables --service neura-worker set NEURA_SKIP_DB_LIFESPAN=1
# (neura-frontend doesn't touch the DB so it doesn't need the flag.)

# Trigger a redeploy:
railway up --service neura-api
```

Railway's PR-env template should carry `NEURA_SKIP_DB_LIFESPAN=1` automatically once it's set on the template — verify by inspecting the env's variables tab in the Railway dashboard.

## How to check preview env health

```bash
# Find the PR env's deploy URLs:
railway link --project neura --environment neura-pr-<N>
railway status

# Curl the healthchecks:
curl -fsS https://neura-api-pr-<N>.up.railway.app/health
curl -fsS https://neura-frontend-pr-<N>.up.railway.app/health

# Tail logs from a service:
railway logs --service neura-api 2>&1 | tail -50
railway logs --service neura-frontend 2>&1 | tail -50
```

If `/health` returns 200 on both services, the deploy is healthy. Look for `lifespan.db_skipped` in the `neura-api` logs — that's the signal that the NEURA-562 gate fired.

## How to override an env var on a single preview

```bash
railway link --project neura --environment neura-pr-<N>
railway variables --service neura-api set FOO=bar
# Triggers an automatic redeploy.
```

Useful for testing a feature flag in isolation without rebuilding the whole production template.

## Cleanup cadence

Railway auto-destroys the PR env when the PR is closed or merged. No manual cleanup needed. If a stuck env hangs around, you can force-delete from the Railway dashboard (`Project Settings → Environments → ...`).

## Limitations and follow-ups

- **No DB integration testing in previews.** PRs that need a real Postgres at preview time should either spin up a local stack via `docker compose` and screenshot the result, or wait for NEURA-562-followup (per-PR Postgres).
- **Webhooks don't work.** No DB means no token storage means GitHub / Slack / Linear can't authenticate against the preview. Test those flows locally or in a personal Railway env.
- **MCP servers return errors.** Both the design-system MCP and the agent-workbench MCP need their respective Postgres. Preview previews will surface `DesignSystemNotConfiguredError` if anything tries to call them.
- **Future:** if preview-time DB validation becomes a recurring need, prefer Option B (per-PR ephemeral Postgres) over Option A (preview points at prod). Option A would be a footgun the first time a destructive migration lands.

## Related

- NEURA-539 — original lifespan-handler outage (the framework on which NEURA-562's gate sits)
- `src/neura/main.py` — the `_connect_db_pool` startup handler with the `NEURA_SKIP_DB_LIFESPAN` gate
- `src/neura/config.py` — the `NEURA_SKIP_DB_LIFESPAN` setting
- `frontend/src/app/health/route.ts` — the frontend healthcheck route
- `railway.toml` — `healthcheckPath = "/health"` (applies to every service in the project)
