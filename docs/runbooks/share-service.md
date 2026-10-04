---
doc_id: runbooks.share-service
title: Runbook — neura-share public document share service
section: runbooks
type: runbook
doc_kind: runbook
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-14'
last_updated: '2026-06-19'
last_reviewed_at: '2026-06-19'
review_due_at: '2026-09-17'
review_cadence: 90d
human_summary: How to create, configure, smoke-test, diagnose, and roll back neura-share, the origin-isolated
  service that serves public hosted documents at share.neura.abhirupghosh.com.
machine_summary: 'neura-share runbook: standalone ASGI app neura.share.app:app on Railway reading the
  main Neura DB and S3 bucket with no auth and none of the main app routes; one-time Railway service creation,
  main API service config, post-deploy smoke test, docs-only Railway failure diagnosis, rollback. Implements
  ADR-0025.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- operator
- agent
systems:
- share-service
- documents
- railway
related_docs:
  implements:
  - decisions.0025-hosted-documents
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: procedure
source_paths:
  md: docs/runbooks/share-service.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-06-14'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# Runbook — `neura-share` public document share service

The origin-isolated service that serves **public** hosted documents at
`share.neura.abhirupghosh.com`. It is a standalone ASGI app (`neura.share.app:app`) that
shares the main Neura DB (read) and S3 bucket but mounts none of the main app's
routes and requires no auth. See ADR
[`0025-hosted-documents.md`](../decisions/0025-hosted-documents.md).

> **Why a separate service/domain?** Hosting arbitrary user HTML same-origin as
> the authenticated app is an XSS/session-theft risk. A distinct origin means a
> script that defeated sanitization + CSP still runs on a cookieless domain and
> cannot reach the main app. Defense in depth.

## What it serves

| Route | Behavior |
|-------|----------|
| `GET /health`, `GET /healthz` | `{"status":"ok"}` — Railway healthcheck |
| `GET /` | bare landing (noindex); no listing — docs are link-only |
| `GET /{share_token}` | renders a **public** doc (sanitized HTML + strict CSP, `frame-ancestors 'none'`); a private or unknown token → identical 404 (no existence leak) |

`project`-visibility documents are **never** served here — they're auth-gated by
the main app at `/api/documents/{id}/content` and viewed via the dashboard
`/d/{token}` page.

## Create the Railway service (one-time)

The service uses its own **`Dockerfile.share`** image. It installs only the
public dependencies pinned in `requirements-share.txt` and imports from
`/app/src`, so it does not read the root `pyproject.toml`/`uv.lock`, resolve the
main app's private harness dependency, or run Alembic. Keep the service's
Railway config-as-code path set to `/railway.share.toml` so the share image,
start command, healthcheck, and watch patterns are versioned with the repo
instead of living only in dashboard state.

1. In the Neura Railway project: **New Service → from the same repo**
   (`abhirupghosh/neura`). Name it `neura-share`.
2. **Settings → Build / Config as Code**: set the service config path to
   `/railway.share.toml`. That file sets `dockerfilePath = Dockerfile.share`, the
   share app start command, `/health`, and narrow watch patterns so docs-only
   or unrelated app changes do not redeploy `neura-share`.
   Do not set `GH_TOKEN` on this service unless Railway logs prove a new build
   dependency needs it; the dedicated share image avoids the private harness
   dependency used by the main app image.
   For every new deployment, open the Railway deployment details and verify the
   config-source indicator for build/deploy settings points at
   `/railway.share.toml`. If the service deploys on a docs-only commit while
   local `scripts/check-railway-watch-patterns.py --config railway.share.toml`
   reports `should_deploy: false`, treat that as live Railway config drift or a
   Railway-side trigger/log issue, not proof that the share app code is broken.
3. **Settings → Deploy → Custom Start Command** should match the config file:
   ```
   sh -c 'exec python -m uvicorn neura.share.app:app --host 0.0.0.0 --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips "*"'
   ```
   The share service uses a Dockerfile deploy, so Railway runs the custom start
   command in exec form. `Dockerfile.share` sets `USER neura`; keep the `sh -c`
   wrapper so `${PORT:-8080}` expands before uvicorn receives it.
4. **Settings → Deploy → Healthcheck Path** should match the config file:
   `/health`.
5. **Variables** (set on `neura-share`):
   - `NEURA_SKIP_ALEMBIC=1` — it must not run migrations.
   - Database: the same main app DB the API uses — `DATABASE_URL` **or** the
     `POSTGRES_HOST/PORT/USER/PASSWORD/DATABASE` set (reference the shared
     Postgres service). Read access is sufficient.
   - S3/MinIO: `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`,
     `S3_BUCKET`, `S3_REGION`, `S3_FORCE_PATH_STYLE`, `S3_SUPPORTS_OBJECT_ACL`
     — the same bucket the API writes documents to.
   - `GITHUB_WEBHOOK_SECRET` is not required for this service. The main app
     still requires it, but `neura-share` has no webhook routes and tolerates a
     missing value on import.
   - It does **not** need `PUBLIC_DOCS_BASE_URL` / `APP_PUBLIC_BASE_URL` (it
     computes no share links).
6. **Networking → Custom Domain**: add `share.neura.abhirupghosh.com` and point the DNS
   `CNAME` at the Railway target. TLS is provisioned by Railway.

## Configure the main API service

Set these on `neura-api` so generated share links resolve correctly:

- `PUBLIC_DOCS_BASE_URL=https://share.neura.abhirupghosh.com`
- `APP_PUBLIC_BASE_URL=https://<dashboard-origin>` (the frontend origin that
  serves the `/d/{token}` viewer, e.g. `https://neura.abhirupghosh.com`)
- optionally `DOCUMENTS_MAX_BYTES` (default `5242880` = 5 MB)

With Infisical (single source of truth — set on `prod` only):
```bash
infisical secrets set --env=prod PUBLIC_DOCS_BASE_URL=https://share.neura.abhirupghosh.com
infisical secrets set --env=prod APP_PUBLIC_BASE_URL=https://neura.abhirupghosh.com
```

## Smoke test after deploy

```bash
curl -fsS https://share.neura.abhirupghosh.com/health            # {"status":"ok"}
curl -fsS https://share.neura.abhirupghosh.com/                  # landing text, X-Robots-Tag: noindex
curl -i  https://share.neura.abhirupghosh.com/does-not-exist     # 404 + CSP default-src 'none'
# Upload a public doc via the dashboard or /mcp/docs, then open its share_url:
curl -i  https://share.neura.abhirupghosh.com/<share_token>      # 200, Content-Security-Policy present
```

Verify the response carries `Content-Security-Policy: default-src 'none'; …;
frame-ancestors 'none'` and `X-Content-Type-Options: nosniff`.

## Diagnosing docs-only Railway failures

If `neura-share` fails on a commit that only changes docs or other files outside
`railway.share.toml` watch patterns:

1. Record the Railway deployment id and the commit SHA. The PR #289 docs-only
   evidence was deployment `074d85bf-383c-4c87-bca9-5c6af0c3824d` on commit
   `4e5dbaba`, while `neura-api`, `neura-worker`, and `neura-frontend` reported
   no deployment needed.
2. Run the local verifier against the same file list:
   ```bash
   git diff --name-only <previous-sha>..<docs-only-sha> > /tmp/share-changed.txt
   uv run --python 3.12 python scripts/check-railway-watch-patterns.py \
     --config railway.share.toml \
     --changed-files /tmp/share-changed.txt \
     --expect-no-deploy
   ```
3. In Railway, verify the failed deployment used `/railway.share.toml` as the
   config-as-code source and that the deployment details show
   `build.watchPatterns` from that file.
4. If Railway did not use `/railway.share.toml`, fix the service config path and
   repeat with another docs-only follow-up push. If it did use the file, inspect
   Railway logs for the actual runtime/build error and record only sanitized
   service names, statuses, config-source booleans, and deployment ids in PR
   evidence.

## Rollback

The share service is read-only and stateless — safe to stop/restart at will.
Stopping it only takes `share.neura.abhirupghosh.com` offline; the main app, project
documents, and uploads are unaffected.
