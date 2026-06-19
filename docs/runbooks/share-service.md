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

## Rollback

The share service is read-only and stateless — safe to stop/restart at will.
Stopping it only takes `share.neura.abhirupghosh.com` offline; the main app, project
documents, and uploads are unaffected.
