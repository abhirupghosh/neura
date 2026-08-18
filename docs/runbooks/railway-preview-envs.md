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
last_updated: '2026-05-27'
last_reviewed_at: '2026-05-27'
review_due_at: '2026-08-27'
review_cadence: 90d
human_summary: "Runbook for Railway PR preview environments \u2014 per-PR Postgres+Redis via reference variables, NEURA_SKIP_DB_LIFESPAN fallback, Infisical sync gotcha, what works and what does not."
machine_summary: "Runbook for Railway PR preview environments \u2014 per-PR Postgres+Redis via reference variables, NEURA_SKIP_DB_LIFESPAN fallback, Infisical sync gotcha, what works and what does not."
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
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-27'
  author: claude-code
  change_type: updated
  summary: Reversed NEURA-562 decision — per-PR Postgres+Redis is now provisioned via Railway reference variables on neura-api/neura-worker (DATABASE_URL/REDIS_URL = ${{ Postgres.* }} / ${{ Redis.* }}). NEURA_SKIP_DB_LIFESPAN remains as a fallback. Added "Infisical → Railway sync gotcha" section documenting the 2026-05-27 API_AUTH_TOKEN production outage and the empty-secret-overwrite rule.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Railway PR Preview Environments

> **Status (May 27, 2026):** Preview envs now boot with a **per-PR Postgres + Redis**. `neura-api` and `neura-worker` resolve `DATABASE_URL` and `REDIS_URL` via Railway reference variables (`${{ Postgres.DATABASE_URL }}` / `${{ Redis.REDIS_URL }}`), so they auto-pick up the PR-specific credentials when Railway provisions the per-env database. `neura-auth` stays prod-only — preview API points at `neura-auth-production-*.up.railway.app` via `AUTH_SERVER_URL`.
>
> **Decision reversal:** NEURA-562 (May 2026) shipped degraded-mode boot via `NEURA_SKIP_DB_LIFESPAN` because per-PR Postgres added ~$5/PR/month and ~30s spin-up. Recovered May 27 once we hit a critical mass of PRs whose checks were blocked by the missing DB. The skip flag remains wired as a fallback for emergencies (see "Fallback: degraded-mode boot" below) but the default expectation is real per-PR Postgres.

## What a preview env is

Every PR opened against `main` triggers Railway to spin up an **ephemeral environment** named `neura-pr-<N>` that contains:

- `neura-api` (Python / FastAPI)
- `neura-frontend` (Next.js standalone)
- `neura-worker` (background queue runner)
- `Postgres` (ephemeral, auto-provisioned per env)
- `Redis` (ephemeral, auto-provisioned per env)

`neura-auth` is deliberately **not** replicated — preview envs share the production auth server. Sessions issued by production auth therefore work transparently in any PR preview.

`neura-frontend`, `neura-api`, and `neura-worker` must talk to **this preview's** public hosts, not production. Hardcoded `https://api.neura.abhirupghosh.com` / `https://neura.abhirupghosh.com` get cloned into every PR and make the preview UI call production. `scripts/railway_preview_wire.py` (run from `.github/workflows/preview-webhooks.yml` on every PR) upserts Railway reference variables:

```
BACKEND_URL=https://${{neura-api.RAILWAY_PUBLIC_DOMAIN}}
FRONTEND_URL=https://${{neura-frontend.RAILWAY_PUBLIC_DOMAIN}}
APP_PUBLIC_BASE_URL=https://${{neura-frontend.RAILWAY_PUBLIC_DOMAIN}}
```

Do **not** put `BACKEND_URL` or `FRONTEND_URL` in Infisical as production hostnames — the Infisical → Railway sync would overwrite the references on the next secret write. Auth stays on production via `AUTH_SERVER_URL`.

Each preview gets a fresh Postgres + Redis with auto-generated credentials. The `Postgres` service mounts a volume and runs `alembic upgrade head` at startup of `neura-api`; PR-specific schema migrations are exercised end-to-end as part of every preview deploy.

## What works in a preview env

| Service | Works | Notes |
|---|---|---|
| `neura-api` `/health` | Yes | Returns `{"status": "ok"}` after lifespan completes |
| `neura-api` DB-touching routes | Yes | Per-PR Postgres is live; alembic runs at startup |
| `neura-frontend` build | Yes | Next.js standalone build runs end-to-end |
| `neura-frontend` `/health` | Yes | `frontend/src/app/health/route.ts` — returns 200 OK, no backend proxy |
| `neura-frontend` SSR/RSC pages that call API | Yes | Proxies to per-PR `neura-api` via `BACKEND_URL` |
| MCP servers (`/mcp/design-system`, etc.) | **No** | The `design_system` database is a separate Postgres DB that exists only in production. Preview MCP calls return `DesignSystemNotConfiguredError` |
| Slack / Linear / GitHub webhooks | Partial | DB is present, but external services route to production webhooks — PR webhook endpoints aren't registered with Slack/Linear/GitHub |
| Better Auth sessions | Yes | Preview shares the production `neura-auth` — log in once at prod, sessions roam |

## How the wiring works

### Reference variables (the load-bearing bit)

`neura-api` and `neura-worker` production env have:

```
DATABASE_URL = ${{ Postgres.DATABASE_URL }}
REDIS_URL    = ${{ Redis.REDIS_URL }}
DESIGN_SYSTEM_DATABASE_URL = postgresql://${{ Postgres.PGUSER }}:${{ Postgres.PGPASSWORD }}@${{ Postgres.RAILWAY_PRIVATE_DOMAIN }}:${{ Postgres.PGPORT }}/design_system
```

Railway resolves these at deploy time against **whatever Postgres/Redis service is in the same environment**. Production picks the prod Postgres. PR previews pick their own ephemeral Postgres. No code change required to switch.

### Per-PR Postgres provisioning

In Railway, the `Postgres` and `Redis` services have **"Replicate in PR Previews"** enabled. When a PR opens, Railway clones the service definitions into the new env, generates fresh credentials, and triggers an initial deployment. `neura-api`'s docker entrypoint then runs `alembic upgrade head` against the empty DB before the FastAPI lifespan starts.

### Intra-preview service URLs

After Railway clones the environment, `scripts/railway_preview_wire.py --pr N` compares the resolved `BACKEND_URL` / `FRONTEND_URL` against this preview's public domains and, if they still point at production, writes the reference templates and redeploys the changed services. Manual repair:

```bash
RAILWAY_API_TOKEN=… RAILWAY_PROJECT_ID=8d9d7787-150f-449f-b5b7-df10a367fc41 \
  python3 scripts/railway_preview_wire.py --pr <N>
# or every open preview:
  python3 scripts/railway_preview_wire.py --all-previews
```

Confirm the frontend is no longer calling production:

```bash
railway variable list --service neura-frontend --environment neura-pr-<N> --json \
  | python3 -c 'import json,sys; v=json.load(sys.stdin); v=v.get("variables",v); print(v.get("BACKEND_URL"))'
```

The value must be `https://neura-api-pr-<N>.up.railway.app`, not `https://api.neura.abhirupghosh.com`.

### Auth flow

`neura-auth` is **not** replicated. `AUTH_SERVER_URL` on `neura-api` resolves to the prod auth server (`https://neura-auth-production-*.up.railway.app`). Sessions issued by prod work in every preview. The frontend proxy injects an HMAC-signed `X-User-Id` header keyed off `API_AUTH_TOKEN`; backend `api_auth_dependency` validates the signature using the same shared secret.

## Fallback: degraded-mode boot

If per-PR Postgres replication is broken (e.g., volume cloning quota hit), neura-api can boot in degraded mode:

```bash
railway link --project neura --environment neura-pr-<N>
railway variables --service neura-api --set NEURA_SKIP_DB_LIFESPAN=1
railway variables --service neura-worker --set NEURA_SKIP_DB_LIFESPAN=1
railway redeploy --service neura-api --yes
railway redeploy --service neura-worker --yes
```

The startup handler in `src/neura/main.py` short-circuits before `asyncpg.create_pool`. The lifespan completes, `/health` answers 200, and DB-touching routes return `external/db_not_configured` from the repository layer. Use this only as an outage stopgap — the primary expectation is real DB.

## Why not use prod DB from previews?

Pointing `DATABASE_URL` at the prod public hostname is the cheapest fix but means any PR that introduces a destructive migration, a test that writes rows, or an agent that loops on `INSERT` would touch prod data. Hard veto.

## How to check preview env health

```bash
# Link the Railway CLI to the PR env:
railway link --project neura --environment neura-pr-<N>
railway status

# Curl the healthchecks:
curl -fsS https://neura-api-pr-<N>.up.railway.app/health
curl -fsS https://neura-frontend-pr-<N>.up.railway.app/health

# Tail logs from a service:
railway logs --service neura-api 2>&1 | tail -50
railway logs --service neura-frontend 2>&1 | tail -50
```

If both `/health` endpoints return 200 and `neura-api` logs show `db.pool_connected dialect=postgres host=postgres.railway.internal`, the deploy is healthy. If logs show `lifespan.db_skipped`, the env is running the degraded fallback (something probably blocked Postgres provisioning — see "Fallback" above).

To confirm reference variables resolved correctly inside the running container:

```bash
railway variables --service neura-api --kv | grep -E "^(DATABASE_URL|REDIS_URL|DESIGN_SYSTEM_DATABASE_URL)="
```

The output shows the fully-resolved URLs, with the PR-specific Postgres/Redis passwords (different from prod).

## Infisical → Railway sync gotcha

> ⚠️ **Production-impacting:** This caused the **2026-05-27 API_AUTH_TOKEN outage** (~6 minutes of full-site 401s after login). Read this before doing any `infisical secrets set --env=prod`.

Neura production secrets are synced from **Infisical → Railway** by an Infisical integration. The integration runs on every Infisical secret write. Crucially:

- **If a key has different values on Infisical and Railway, the Infisical value wins.**
- **An empty string in Infisical counts as a value** — the integration overwrites the Railway value with `""`.

This means: any Railway env var that is non-empty on Railway but **empty or missing in Infisical** will be silently cleared the next time anyone runs `infisical secrets set` against prod, for any unrelated key. The clearing happens to every affected key in the sync, not just the one being written.

### The 2026-05-27 incident

- `API_AUTH_TOKEN` was non-empty on Railway (`bc65b5c0…`) but **empty in Infisical**.
- An unrelated `infisical secrets set --env=prod AUTOMATIONS_ENABLED=true` triggered a full Infisical → Railway sync.
- The empty Infisical value for `API_AUTH_TOKEN` overwrote the Railway value across **all three services** (neura-api, neura-worker, neura-frontend).
- The frontend proxy lost the bearer token; every API call returned 401 "Invalid or missing API token" until the token was restored manually.

### Pre-flight audit before any `infisical secrets set` on prod

Run this **before** changing any production secret in Infisical:

```bash
# 1. List Infisical keys with empty string values (sync-time bombs).
infisical export --env=prod --format=dotenv | grep -E "=''$" | sed "s/=''$//" | sort > /tmp/infisical-empty.txt

# 2. For each empty key, check whether Railway has a non-empty value.
cd /home/abhirup/code/neura
while read key; do
  for svc in neura-api neura-worker neura-frontend; do
    val=$(railway variables --service "$svc" --kv 2>/dev/null | grep -E "^${key}=" | cut -d= -f2-)
    if [ -n "$val" ]; then
      echo "TIME-BOMB: $svc.$key (empty in Infisical, '${val:0:20}…' on Railway)"
    fi
  done
done < /tmp/infisical-empty.txt
```

Any key that appears in the output will be wiped the moment you run the next `infisical secrets set`. Backfill it into Infisical first:

```bash
RAILWAY_VAL=$(railway variables --service neura-api --kv | grep "^KEY=" | cut -d= -f2-)
infisical secrets set --env=prod "KEY=$RAILWAY_VAL"
```

### Remediation if it happens again

1. Identify the wiped key by curl'ing prod with the previous expected behavior and inspecting which auth/feature went dark.
2. Restore the value on **all three services** with `railway variables --service <svc> --set KEY=<value> --skip-deploys`.
3. Set the same value in Infisical so the next sync preserves it.
4. `railway redeploy --service <svc> --yes` for each affected service.
5. Add a row to the audit table in this runbook.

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

- **`design_system` database is prod-only.** It's a separate Postgres DB on the same cluster, not auto-created per preview. Design-system MCP routes return `DesignSystemNotConfiguredError` in previews. If a PR needs to validate design-system changes, point `DESIGN_SYSTEM_DATABASE_URL` at staging or run the test locally.
- **External webhooks route to prod.** GitHub / Slack / Linear deliver to the production webhook URLs registered with each provider; a PR preview's webhook endpoints are never called by the external service. Test webhook-handling PRs locally or against a personal Railway env with ngrok forwarding.
- **Cost.** Each active preview burns ~$5/month for the extra Postgres + Redis. Close stale PRs promptly; Railway tears the env down on close/merge.
- **Cold-start time.** Per-PR Postgres adds ~30s to first deploy while the volume initializes and alembic runs.

## Related

- NEURA-539 — original lifespan-handler outage (the framework `NEURA_SKIP_DB_LIFESPAN` sits on)
- NEURA-562 — degraded-mode boot fallback (now secondary path, primary is per-PR Postgres)
- `src/neura/main.py` — the `_connect_db_pool` startup handler with the `NEURA_SKIP_DB_LIFESPAN` gate
- `src/neura/config.py` — the `NEURA_SKIP_DB_LIFESPAN`, `DATABASE_URL`, `REDIS_URL` settings
- `frontend/src/app/health/route.ts` — the frontend healthcheck route
- `railway.toml` — `healthcheckPath = "/health"` (applies to every service in the project)
- `CLAUDE.md` § "Environment Variables" — Infisical is the source of truth for prod secrets
