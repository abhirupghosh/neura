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
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of the Railway deployment — services, env vars, preview envs, health checks, migrations on boot."
machine_summary: "Three Railway services (neura-api, neura-worker, neura-frontend) per railway.toml; Dockerfile + docker-entrypoint.sh + gosu drop privileges + chown volume. Infisical injects secrets. Alembic runs in deploy-production.sh. NEURA_SKIP_DB_LIFESPAN flag for preview envs."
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
order: 10
summary: "Architecture of the Railway deployment — services, env vars, preview envs, health checks."
---

# Deployment Architecture

> **Companion HTML:** [deployment.html](deployment.html)

Neura runs on Railway across three services (`neura-api`, `neura-worker`,
`neura-frontend`) plus a managed Postgres service and a Redis service.
Builds are Dockerfile-driven; secrets are injected via Infisical per
[ADR-0014][adr14]; Alembic migrations run inside the deploy script before
the app boots. Per [ADR-0013][adr13] (and detailed in
[`postgres-cutover.md`](postgres-cutover.md)), the app is Postgres-only.

## Components

| Component | Source | Purpose |
|---|---|---|
| `railway.toml` | [`railway.toml`][railway] | Build = `dockerfile`. Deploy: `healthcheckPath=/health`, `healthcheckTimeout=60`, `restartPolicyType=on_failure`, `restartPolicyMaxRetries=5`. |
| Python Dockerfile | [`Dockerfile`][dockerfile] | Python 3.12-slim, uv-driven dependency install, `neura` non-root user (uid 1000), gosu installed for the entrypoint privilege drop. |
| `docker-entrypoint.sh` | [`scripts/docker-entrypoint.sh`][entrypoint] | Runs as root: chown the Railway volume mount to `neura:neura`, then `gosu neura` to drop privileges and `exec` the CMD. |
| `deploy-production.sh` | [`scripts/deploy-production.sh`][deploy] | Pre-boot: `alembic upgrade head` against `DATABASE_URL`. |
| Frontend Dockerfile | [`frontend/Dockerfile`][fe_dockerfile] | Next.js production build; mounted at `neura-frontend`. |
| Auth-server Dockerfile | [`auth-server/Dockerfile`][auth_dockerfile] | Better Auth standalone service. |
| `.infisical.json` | [`.infisical.json`][infisical_cfg] | Workspace + default env (`prod`). |
| Seed script | [`scripts/seed_users.py`][seed] | Idempotent user-table seed; runs once per deploy. |
| `NEURA_SKIP_DB_LIFESPAN` | [`config.py`][config] | Preview-env flag — skip pool connect when Railway PR envs inherit `DATABASE_URL` without a paired Postgres service (NEURA-562). |
| `prototype_asset_dir` | [`config.py`][config] + `main.py` static mount | Railway volume mount at `/app/var/prototype-assets` for prototype assets. |

## Data flow

```
git push origin main
  │
  ▼
Railway build pipeline
  │  per service: docker build using Dockerfile (or frontend/Dockerfile)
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

## Lifecycle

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
   60s for the first probe to pass.
8. **Steady state** — Restart policy: `on_failure`, max 5 retries.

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
  set the identity in Railway's variable group; smoke-test by running
  `infisical secrets get DATABASE_URL --env=prod --plain` from a
  Railway shell.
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

## Governing decisions

- [ADR-0013 — Postgres cutover][adr13]
- [ADR-0014 — Infisical secrets management][adr14]

## References

- Postgres cutover: [`postgres-cutover.md`](postgres-cutover.md)
- Security posture: [`security.md`](security.md)
- Repo CLAUDE.md (env-var section): [`../../CLAUDE.md`](../../CLAUDE.md)

[railway]: ../../railway.toml
[dockerfile]: ../../Dockerfile
[entrypoint]: ../../scripts/docker-entrypoint.sh
[deploy]: ../../scripts/deploy-production.sh
[fe_dockerfile]: ../../frontend/Dockerfile
[auth_dockerfile]: ../../auth-server/Dockerfile
[infisical_cfg]: ../../.infisical.json
[seed]: ../../scripts/seed_users.py
[config]: ../../src/neura/config.py
[main]: ../../src/neura/main.py
[adr13]: ../decisions/0013-postgres-cutover.md
[adr14]: ../decisions/0014-infisical-secrets.md
