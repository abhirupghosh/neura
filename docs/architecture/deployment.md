---
doc_id: architecture.deployment
title: "Deployment Architecture"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-08-09'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of the Railway deployment — services, env vars, preview envs, health checks, migrations on boot."
machine_summary: "Railway services neura-api, neura-worker (arq queue plus co-located GTM Temporal worker), and neura-frontend use root railway.toml. The repo config for the origin-isolated neura-share public document app is railway.share.toml, and Railway must point that service at Dockerfile.share before watch-pattern no-op evidence is valid. railway.worker.toml is retained only for an optional future split-out neura-sales-worker service. Main Python services use Dockerfile + docker-entrypoint.sh + gosu drop privileges + chown volume and need a read-scoped GH_TOKEN build variable for the private harness dependency. neura-share uses a dedicated public-dependency image with USER neura and sh -c PORT expansion, avoiding the private harness build dependency and root pyproject/uv.lock. Infisical injects secrets. Alembic runs in deploy-production.sh for main app services. NEURA_SKIP_DB_LIFESPAN flag for preview envs."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- architecture
- deployment
- railway
- infisical
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  - architecture.postgres-cutover
  governed_by:
  - decisions.0014-infisical-secrets-management
  - decisions.0013-postgres-cutover-from-mysql
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.security
  - architecture.connector-readiness
  - decisions.0028-website-inquiry-ingest
  - api.webhook-website-inquiry
recommended_next_docs:
- architecture.security
- architecture.postgres-cutover
disclosure_group: reference
source_paths:
  md: docs/architecture/deployment.md
  html: docs/architecture/deployment.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-08-09'
  author: website-inquiry-ingest
  change_type: updated
  summary: Cited ADR-0028 (website inquiry ingest) — neura-api now carries the marketing
    site's store of record, with WEBSITE_INQUIRIES_ENABLED / WEBSITE_INQUIRY_INGEST_SECRET
    / POSTHOG_* as new Infisical-managed settings.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content during Phase 2 PR3 of the docs overhaul (project 012).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-06-16'
  author: neura-worker-service-author
  change_type: updated
  summary: Documented the neura-sales-worker service (GTM Temporal worker) and its
    railway.worker.toml config; clarified it is distinct from neura-worker (arq).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-19'
  author: unified-intelligence-orchestrator
  change_type: updated
  summary: Documented the neura-share Railway service, railway.share.toml config,
    docs-only no-op evidence expectation, and current co-located sales-worker posture.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: unified-intelligence-orchestrator
  change_type: updated
  summary: Clarified the neura-share Dockerfile start command must run through gosu
    and sh -c so Railway keeps non-root execution and expands PORT.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: unified-intelligence-orchestrator
  change_type: updated
  summary: Switched neura-share to Dockerfile.share so it builds only public
    share-service dependencies and no longer needs the private harness build token.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: unified-intelligence-orchestrator
  change_type: updated
  summary: Clarified the main Python image build-token requirement and isolated
    neura-share dependencies in requirements-share.txt.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: unified-intelligence-orchestrator
  change_type: updated
  summary: Added Railway deployment-details checks for neura-share config-source
    and watch-pattern drift after a docs-only deployment still triggered the service.
  content_changed: true
  reviewers: []
  related_pr: '289'
order: 10
summary: "Architecture of the Railway deployment — services, env vars, preview envs, health checks."
---

# Deployment Architecture

> **Companion HTML:** [deployment.html](deployment.html)

Neura runs on Railway across three core web/queue services (`neura-api`,
`neura-worker`, `neura-frontend`) plus a managed Postgres service and a Redis
service. The origin-isolated public document share app runs as `neura-share`
and must point at its own config-as-code file before watch patterns are
meaningful — see [Public document share service](#public-document-share-service-neura-share).
The GTM sales Temporal worker currently runs inside `neura-worker`; the old
`railway.worker.toml` split-out config is retained only as an optional future
service template — see [Sales Temporal worker](#sales-temporal-worker-inside-neura-worker).
Builds are Dockerfile-driven; secrets are injected via Infisical per
[ADR-0014][adr14]. For the main app services, Alembic migrations run inside the
deploy script before the app boots. Per [ADR-0013][adr13] (and detailed in
[`postgres-cutover.md`](postgres-cutover.md)), the app is Postgres-only.

## Components

| Component | Source | Purpose |
|---|---|---|
| `railway.toml` | [`railway.toml`][railway] | Shared config for `neura-api`/`neura-worker`/`neura-frontend`. Build = `DOCKERFILE`. Deploy: `healthcheckPath=/health`, `healthcheckTimeout=300`, `restartPolicyType=ON_FAILURE`, `restartPolicyMaxRetries=5`. |
| `railway.share.toml` | [`railway.share.toml`][sharecfg] | Repo config for `neura-share`, the origin-isolated public document share app. Build = [`Dockerfile.share`][share_dockerfile]; start command runs `neura.share.app`; deploy has `/health`; watch patterns are intentionally narrow so docs-only and unrelated app changes do not redeploy this service after Railway points the service at this file. |
| Share Dockerfile | [`Dockerfile.share`][share_dockerfile] | Python 3.12-slim image for `neura-share` only. Installs [`requirements-share.txt`][share_requirements], copies `src/`, sets `PYTHONPATH=/app/src`, and runs as `USER neura`. It does not read the root project metadata, install the main app project, or resolve the private harness dependency. |
| `railway.worker.toml` | [`railway.worker.toml`][workercfg] | Deprecated optional split-out config for a future standalone `neura-sales-worker` service. It is not referenced by an active service while the GTM Temporal worker runs inside `neura-worker`. |
| Python Dockerfile | [`Dockerfile`][dockerfile] | Python 3.12-slim, uv-driven dependency install, `neura` non-root user (uid 1000), gosu installed for the entrypoint privilege drop. The builder stage fetches the private harness dependency and therefore needs a read-scoped `GH_TOKEN` build variable on `neura-api` and `neura-worker`. |
| `docker-entrypoint.sh` | [`scripts/docker-entrypoint.sh`][entrypoint] | Runs as root: chown the Railway volume mount to `neura:neura`, then `gosu neura` to drop privileges and `exec` the CMD. |
| `deploy-production.sh` | [`scripts/deploy-production.sh`][deploy] | Pre-boot: `alembic upgrade head` against `DATABASE_URL`. |
| Frontend Dockerfile | [`frontend/Dockerfile`][fe_dockerfile] | Next.js production build; mounted at `neura-frontend`. |
| Auth-server Dockerfile | [`auth-server/Dockerfile`][auth_dockerfile] | Better Auth standalone service. |
| `.infisical.json` | [`.infisical.json`][infisical_cfg] | Workspace + default env (`prod`). |
| Seed script | [`scripts/seed_users.py`][seed] | Idempotent user-table seed; runs once per deploy. |
| `NEURA_SKIP_DB_LIFESPAN` | [`config.py`][config] | Preview-env flag — skip pool connect when Railway PR envs inherit `DATABASE_URL` without a paired Postgres service (NEURA-562). |
| `prototype_asset_dir` | [`config.py`][config] + `main.py` static mount | Railway volume mount at `/app/var/prototype-assets` for prototype assets. |

## Main App Data Flow

```
git push origin main
  │
  ▼
Railway build pipeline
  │  per service: docker build using Dockerfile (or frontend/Dockerfile)
  │  neura-api/neura-worker root image: GH_TOKEN build variable required for private harness fetch
  │  neura-share image: requirements-share.txt only, no GH_TOKEN/private harness fetch
  ▼
Image push to Railway registry
  │
  ▼
Railway deploy
  │  Infisical injects secrets into env per .infisical.json (workspace=neura, env=prod)
  │
  ▼
docker-entrypoint.sh (root)
  │  chown /app/var/prototype-assets neura:neura
  │  exec gosu neura "$@"
  │
  ▼
deploy-production.sh
  │  alembic upgrade head
  │  scripts/seed_users.py (idempotent)
  │
  ▼
uvicorn neura.main:app
  │  create_app() — middleware, routers, MCP mounts
  │  lifespan startup:
  │    ├─ DatabasePool.connect (unless NEURA_SKIP_DB_LIFESPAN)
  │    ├─ MCPClientManager.start_all
  │    ├─ load workspace tokens from DB
  │    ├─ Phase 1 pollers (Figma, Railway)
  │    └─ Slack Bolt mount (HTTP + optional Socket Mode)
  ▼
Railway health check ──► GET /health → {"status": "ok"}
  │
  ▼ pass
Service marked healthy; traffic routed.
```

## Main App Lifecycle

1. **Build** — Railway resolves `dockerfilePath` per service. The Python
   Dockerfile installs `uv`, syncs deps, copies source, then creates the
   `neura` user and chowns `/app`.
2. **Deploy** — Image promoted; new container started.
3. **Entrypoint** — `docker-entrypoint.sh` runs as root; chowns the
   volume mount root (Railway volumes attach as `root:root` regardless
   of image `USER`), then `gosu neura exec ...`.
4. **Migration** — `deploy-production.sh` runs `alembic upgrade head`
   against `DATABASE_URL`. Idempotent — re-running on an up-to-date DB
   is a no-op.
5. **Seed** — `scripts/seed_users.py` inserts missing seed users
   (admin, test, agent). Idempotent.
6. **App start** — `uvicorn neura.main:app` boots the FastAPI process.
   The custom lifespan in [`main.py`][main] runs every legacy
   `on_event("startup")` handler before yielding (NEURA-539).
7. **Health gate** — Railway probes `/health` every few seconds; up to
   300s for the first probe to pass.
8. **Steady state** — Restart policy: `ON_FAILURE`, max 5 retries.

## Failure modes

- **Preview env DB host unresolvable.** Railway preview envs inherit
  `DATABASE_URL` pointing at `postgres.railway.internal` but don't run
  their own Postgres. Mitigation: set `NEURA_SKIP_DB_LIFESPAN=1` per
  preview env (NEURA-562); the app boots with a degraded DB story; routes
  that need the DB short-circuit on `db_pool is None`.
- **Volume not yet attached at chown.** Brand-new volumes attach
  `root:root`; first boot's chown succeeds. Subsequent boots see
  `neura:neura` and the chown is a no-op. If the volume is missing
  entirely, the chown returns ENOENT — entrypoint logs and continues
  (prototype assets become ephemeral).
- **Alembic migration fails mid-deploy.** The container exits non-zero;
  Railway marks the deploy failed and rolls back to the previous image.
  Mitigation: run `alembic upgrade head` against the same DB locally
  before the push.
- **Infisical not configured.** Without the machine-identity service
  account, `infisical run` fails and the container exits. Mitigation:
  set the identity in Railway's variable group; smoke-test access with a
  metadata-only command or a non-secret sentinel. Do not print production
  database URLs, token values, or other secret payloads into logs or PR comments.
- **Share service config path drift.** If a docs-only or unrelated app change
  redeploys `neura-share`, the Railway service is probably not using
  [`railway.share.toml`][sharecfg] as its Config-as-code path, or its watch
  behavior has not been verified. Railway deployment details expose the config
  source for build/deploy settings; that source must be `/railway.share.toml`
  before repo watch-pattern evidence is meaningful. Mitigation: set the service
  Config-as-code path to `/railway.share.toml`, confirm the deployment details
  show `build.watchPatterns` from that file, and record a docs-only no-op
  deploy proof before treating the share service as rollout-ready.
- **Claude CLI refuses as root.** The CLI rejects
  `--dangerously-skip-permissions` for `uid == 0`. Mitigated by gosu
  privilege drop in the entrypoint — the app process runs as `neura`,
  not root.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Infisical → env | required | asyncpg Postgres URL. |
| `REDIS_URL` | Infisical → env | `redis://localhost:6379` | Cache + tool LRU. |
| `API_AUTH_TOKEN` | Infisical → env | `""` | Shared bearer for read-only MCP. |
| `NEURA_SKIP_DB_LIFESPAN` | env | `0` | Preview-env opt-out. |
| `PORT` | Railway → env | `8000` | uvicorn port. |
| `WORK_DIR` | env | `/tmp/neura-work` | Per-flow scratch dir. |
| `LANGFUSE_*` | Infisical → env | optional | Observability. |
| `prototype_asset_dir` | env | `/app/var/prototype-assets` | Railway volume mount path. |
| `WEBSITE_INQUIRIES_ENABLED` | Infisical → env | `false` | Gates `POST /webhook/website-inquiry`; off ⇒ 503. |
| `WEBSITE_INQUIRY_INGEST_SECRET` | Infisical → env | `""` | HMAC secret shared with `neura-website`; empty ⇒ 503 (never fail open). |
| `POSTHOG_PERSONAL_API_KEY` | Infisical → env | `""` | Empty ⇒ the inquiry snapshot cron is a quiet no-op. |

## Public document share service (`neura-share`)

Hosted document sharing uses an origin-isolated FastAPI app,
`neura.share.app:app`, deployed as the `neura-share` Railway service. It serves
public share tokens under the share domain and keeps the main authenticated
Neura app isolated from public document rendering. See [ADR-0025][adr25] and the
[share-service runbook][share_runbook] for the operational details.

| Aspect | Value |
|---|---|
| Service | `neura-share` |
| Config file | [`railway.share.toml`][sharecfg] (must be set as the service's Config-as-code path) |
| Build | Dedicated [`Dockerfile.share`][share_dockerfile] (`dockerfilePath = "Dockerfile.share"`) |
| Start command | `sh -c 'exec python -m uvicorn neura.share.app:app --host 0.0.0.0 --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips "*"'` |
| Runtime user | `Dockerfile.share` sets `USER neura`; the start command keeps `sh -c` only for Railway Dockerfile env expansion. |
| Migrations | **None in the start command.** `neura-api` owns Alembic. |
| Healthcheck | `GET /health` |
| Restart policy | `ON_FAILURE`, max 5 retries |
| Watch patterns | Narrow share/runtime dependencies only; docs and frontend files are intentionally excluded. |

`neura-share` does not build the root Python image and should not need the
read-scoped private dependency build token used by the main app image. It also
does not read the root `pyproject.toml` or `uv.lock`; share dependencies are
pinned in [`requirements-share.txt`][share_requirements]. If Railway logs ask
for `GH_TOKEN`, treat that as a signal that the service is not using
`Dockerfile.share` or that a new dependency crossed the share boundary.

The key rollout invariant is config-path ownership: if `neura-share` deploys on
docs-only changes, do not treat the failed deployment as an application-code
signal until a Railway operator verifies the service is pointed at
`/railway.share.toml`, the deployment details show the `build.watchPatterns`
from that file, and that a follow-up docs-only push leaves the service as no-op.
PR #289 observed `neura-share` deployment
`074d85bf-383c-4c87-bca9-5c6af0c3824d` on docs-only commit `4e5dbaba` even
though the repo verifier reported `should_deploy: false`; that is current
evidence of live config/watch drift or a Railway-side trigger/log issue.

## Sales Temporal worker inside `neura-worker`

The GTM sales vertical executes Neuron runs (`gtm_roster`, `gtm_field_enrich`)
on the [neura-harness][harness] (axon) Temporal substrate. Submitting a run
enqueues a `NeuronRunWorkflow` on a Temporal Cloud task queue; **a worker must
be polling that queue or runs sit pending forever.** The active deployment runs
that Temporal poller inside `neura-worker` as a supervised background thread
started by `python -m neura.queue.run_worker`.

[`railway.worker.toml`][workercfg] is retained only for the optional future case
where the Temporal poller is split back out into a standalone
`neura-sales-worker` service. Do not point an active Railway service at that
file unless `SALES_WORKER_ENABLED=0` is also set on `neura-worker`, otherwise
the same poller could run in two places.

| Aspect | Active deployment |
|---|---|
| Service | `neura-worker` |
| Config file | [`railway.toml`][railway] |
| Queue worker start | `python -m neura.queue.run_worker` |
| Sales poller start | Supervised background thread inside `neura.queue.run_worker` |
| Optional split-out config | [`railway.worker.toml`][workercfg], only if the poller is deliberately moved back to `neura-sales-worker` |
| Healthcheck | `neura-worker` serves `/health` through the root config |
| Restart policy | Root `railway.toml` policy while co-located |

### Environment (Infisical → Railway, `prod`)

The active `neura-worker` service must receive these secrets (sync the Infisical
environment to `neura-worker` the same way the other services get theirs):

| Var | Purpose |
|---|---|
| `AXON_TEMPORAL_ADDRESS` | Temporal Cloud gRPC endpoint, e.g. `<ns>.<acct>.tmprl.cloud:7233`. |
| `AXON_TEMPORAL_NAMESPACE` | Temporal Cloud namespace. |
| `AXON_TEMPORAL_API_KEY` | Temporal Cloud API key. When set, the client forces TLS automatically. |
| `AXON_TEMPORAL_TLS` | `1`/`true` to force TLS when not using an API key (belt-and-suspenders with the API key). |
| `AXON_TEMPORAL_TASK_QUEUE` | Task queue (default `axon-harness`). **Must match the submitter** (`neura.sales.submit` / API). |
| Provider keys | Whatever `build_field_enrich_runtime()` needs for live field enrichment; absent ⇒ deterministic stub mode. |

The poller and the submitter both resolve their connection from the same
`AXON_TEMPORAL_*` env via `temporal_settings()`, so aligning these variables on
the active worker service and API submitter is what guarantees submitted runs
reach this poller.

> **Invariant — submitter and poller must match.** The API submitter
> (`neura.server.api_sales` / `neura.sales.submit`) and the active `neura-worker`
> sales poller **must** share identical `AXON_TEMPORAL_TASK_QUEUE`,
> `AXON_TEMPORAL_NAMESPACE`, and `AXON_TEMPORAL_ADDRESS`. A mismatch lands
> submitted runs on a queue nothing is polling, so they sit "running" forever.

> **Optional split-out policy.** If the poller is ever split back into a
> standalone `neura-sales-worker`, `railway.worker.toml` sets
> `restartPolicyMaxRetries` very high on purpose. A low cap can be exhausted by a
> transient Temporal Cloud outage and then permanently park the poller. Pair any
> split-out service with an alert on restart count or a no-live-poller check.

### Verifying it's polling

1. **Logs.** On boot the sales poller prints one line:
   `GTM worker polling axon-harness @ <address> (ns=<ns>, auth=api-key+tls)`.
   `auth=api-key+tls` confirms it connected to Temporal Cloud (not a plaintext
   localhost fallback). If you see `auth=plaintext` in prod, `AXON_TEMPORAL_*`
   was not injected.
2. **Temporal Cloud UI.** The namespace's *Workers* / task-queue view for
   `axon-harness` should list a live poller.
3. **End-to-end.** Submit a run (`python -m neura.sales.submit` against the same
   env, or via the API). It should transition out of pending and complete; with
   no worker it would hang.

## Governing decisions

- [ADR-0013 — Postgres cutover][adr13]
- [ADR-0014 — Infisical secrets management][adr14]
- [ADR-0025 — Hosted documents with an origin-isolated public share service][adr25]
- [ADR-0028 — Website inquiry ingest][adr28] — `neura-api` now carries the marketing site's store of record, so its uptime is a marketing-form dependency.

## References

- Postgres cutover: [`postgres-cutover.md`](postgres-cutover.md)
- Security posture: [`security.md`](security.md)
- Repo CLAUDE.md (env-var section): [`../../CLAUDE.md`](../../CLAUDE.md)
- Railway config-as-code reference: <https://docs.railway.com/config-as-code/reference>
- Railway build watch paths reference: <https://docs.railway.com/builds/build-configuration>

[adr28]: ../decisions/0028-website-inquiry-ingest.md
[railway]: ../../railway.toml
[sharecfg]: ../../railway.share.toml
[workercfg]: ../../railway.worker.toml
[share_runbook]: ../runbooks/share-service.md
[harness]: https://github.com/abhirupghosh/neura-harness
[dockerfile]: ../../Dockerfile
[share_dockerfile]: ../../Dockerfile.share
[share_requirements]: ../../requirements-share.txt
[entrypoint]: ../../scripts/docker-entrypoint.sh
[deploy]: ../../scripts/deploy-production.sh
[fe_dockerfile]: ../../frontend/Dockerfile
[auth_dockerfile]: ../../auth-server/Dockerfile
[infisical_cfg]: ../../.infisical.json
[seed]: ../../scripts/seed_users.py
[config]: ../../src/neura/config.py
[main]: ../../src/neura/main.py
[adr13]: ../decisions/0013-postgres-cutover-from-mysql.md
[adr14]: ../decisions/0014-infisical-secrets-management.md
[adr25]: ../decisions/0025-hosted-documents.md
