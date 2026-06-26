---
doc_id: runbooks.agent-workbench-r2-setup
title: Agent Workbench - R2 + Infisical Setup
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: One-time operations runbook for provisioning Cloudflare R2 and Infisical secrets used by Agent Workbench MCP evidence uploads.
machine_summary: Agent Workbench R2 setup runbook covering R2 bucket provisioning, scoped Cloudflare credentials, Infisical prod secrets, agent_workbench database settings, MCP readiness probes, and rollback.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- agent-workbench
- r2
- infisical
- mcp
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0001-agent-workbench-mcp
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.infisical-railway-sync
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
  author: codex
  change_type: updated
  summary: Corrected the runbook against shipped Agent Workbench code, including actual readiness response shape, migration command, R2 key behavior, and rollback.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 60
summary: One-time operations runbook for provisioning Cloudflare R2 and Infisical secrets used by Agent Workbench MCP evidence uploads.
source_paths:
  md: docs/runbooks/agent-workbench-r2-setup.md
  html: docs/runbooks/agent-workbench-r2-setup.html
---

# Agent Workbench - R2 + Infisical Setup

## Scope

Use this runbook when provisioning or repairing the object-storage side of Agent Workbench. The code path is:

- `src/neura/agent_workbench/storage.py` builds R2 keys, decodes base64, enforces upload caps, and calls S3.
- `src/neura/storage/s3.py` uses `aioboto3` with S3v4 path-style addressing.
- `src/neura/agent_workbench/evidence_mcp.py` calls storage from `upload_evidence` and `get_evidence`.
- `src/neura/agent_workbench/pool.py` reads the Postgres DSN independently from R2 settings.

## Severity

* **SEV-3** — R2 readiness reports `degraded` but the rest of Neura functions; agents can't upload evidence. Diagnose and restore within 24h.
* **SEV-2** — both `/mcp/pr-evidence` and `/mcp/agent-memory` returning `degraded` (likely a Postgres-side issue, not R2). Route to [`smoke-mcp-tools`](smoke-mcp-tools.md).
* **SEV-1** — R2 credentials leaked. Route to [`secret-rotation`](secret-rotation.md) "emergency" flavor first; only return here once new credentials are seated in Infisical.

## Prerequisites

- Cloudflare account access with permission to create R2 buckets and scoped R2 API tokens.
- Infisical access to project `neura`, environment `prod`.
- Railway access to the production Neura project.
- A per-user Neura API key for write-tool smoke tests, or shared `API_AUTH_TOKEN` for read-only `/ready` checks.
- `infisical`, `railway`, `jq`, and `curl` installed locally.

## Current Defaults In Code

| Setting | Default / behavior |
|---|---|
| `R2_BUCKET` | `neura-agent-workbench` |
| `R2_REGION` | `auto` |
| `R2_PUBLIC_BY_DEFAULT` | `false`; upload callers still pass `public` per artifact |
| `AGENT_WORKBENCH_MAX_UPLOAD_BYTES` | `25 * 1024 * 1024` decoded bytes |
| `AGENT_WORKBENCH_DATABASE_URL` | Preferred asyncpg DSN for the `agent_workbench` schema |
| `DESIGN_SYSTEM_DATABASE_URL` | Fallback DSN when `AGENT_WORKBENCH_DATABASE_URL` is blank |

## Procedure

### 1. Create The R2 Bucket

In Cloudflare: R2 -> Create bucket.

- Name: `neura-agent-workbench`
- Location hint: automatic
- Default storage class: Standard
- Public access: disabled

Leave object lock and lifecycle rules off for v1. Evidence rows can be hard-deleted by the MCP tool; a lifecycle policy would make deletion semantics harder to reason about.

### 2. Create A Scoped R2 API Token

In Cloudflare: R2 -> Manage API tokens -> Create API token.

- Permission: Object Read & Write
- Bucket scope: `neura-agent-workbench` only
- TTL: non-expiring is acceptable for v1; rotate at least yearly
- Allowed IPs: leave blank unless Railway egress IPs are pinned later

Copy the Access Key ID, Secret Access Key, and S3 API endpoint. The endpoint should look like:

```text
https://<account-id>.r2.cloudflarestorage.com
```

Do not use the public R2 dev URL as `R2_ENDPOINT_URL`.

### 3. Store Secrets In Infisical `prod`

```bash
infisical secrets set --env=prod R2_ACCESS_KEY_ID=<access-key-id>
infisical secrets set --env=prod R2_SECRET_ACCESS_KEY=<secret-access-key>
infisical secrets set --env=prod R2_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
```

Set `R2_PUBLIC_BASE_URL` only if the bucket later gets an approved public hostname:

```bash
infisical secrets set --env=prod R2_PUBLIC_BASE_URL=https://pub-<hash>.r2.dev
```

Do not set `R2_PUBLIC_BASE_URL` to `R2_ENDPOINT_URL` or any
`*.r2.cloudflarestorage.com` URL. That hostname is the authenticated S3 API
endpoint; browsers will fail with `InvalidArgument: Authorization`. When
`R2_PUBLIC_BASE_URL` is unset, Neura keeps evidence private and API readers mint
short-lived presigned display URLs.

Do not set duplicate values in `dev` or `staging`; this repo treats `prod` as the imported source of truth for shared secrets.

### 4. Confirm The Database DSN

Agent Workbench health depends on Postgres before it depends on R2. Ensure one of these is available to the API service:

```bash
infisical secrets get --env=prod AGENT_WORKBENCH_DATABASE_URL --plain
infisical secrets get --env=prod DESIGN_SYSTEM_DATABASE_URL --plain
```

`AGENT_WORKBENCH_DATABASE_URL` should point at the Postgres instance that hosts schema `agent_workbench`. If it is blank, `DESIGN_SYSTEM_DATABASE_URL` is the code-level fallback.

### 5. Apply Agent Workbench Migrations

Run the forward-only migration runner through Infisical:

```bash
infisical run --env=prod -- uv run python -m neura.agent_workbench.migrations.runner
```

Expected output is either:

```text
Applied agent_workbench migrations:
  - 001_init
```

or:

```text
agent_workbench: already up to date.
```

The migration creates `agent_workbench.pr_link`, `agent_workbench.pr_evidence`, `agent_workbench.agent_learning`, and `agent_workbench.schema_migrations`.

### 6. Sync Infisical Into Railway

Use the native Infisical -> Railway integration when it is enabled. If it is not enabled or appears stale, run the fallback script from the repo root:

```bash
scripts/sync-secrets-to-railway.sh --service=neura-api --dry-run
scripts/sync-secrets-to-railway.sh --service=neura-api
```

The Agent Workbench MCP servers run in the API service, so `neura-api` is the required service for R2 and DB settings. Sync worker/frontend only if another deployed process starts using these variables.

### 7. Verify Readiness

Readiness is bearer-authenticated. With the shared token loaded:

```bash
curl -fsS https://api.neura.abhirupghosh.com/mcp/pr-evidence/ready \
  -H "Authorization: Bearer $API_AUTH_TOKEN" | jq .

curl -fsS https://api.neura.abhirupghosh.com/mcp/agent-memory/ready \
  -H "Authorization: Bearer $API_AUTH_TOKEN" | jq .
```

Expected healthy shape:

```json
{
  "status": "healthy",
  "checks": {
    "db_pool": {
      "status": "healthy",
      "pool_status": {
        "state": "connected"
      }
    }
  },
  "transport": "streamable_http"
}
```

If `status` is `degraded`, inspect `checks.db_pool.error`. The most common causes are missing `AGENT_WORKBENCH_DATABASE_URL`/`DESIGN_SYSTEM_DATABASE_URL`, unapplied migrations, or a DB connection failure.

### 8. Optional Write Smoke Test

Use a per-user token, not the shared service token. Write tools intentionally reject shared-token writes.

1. Call `record_learning` against `/mcp/agent-memory` with a test tag such as `ops:smoke`.
2. Call `upload_evidence` against `/mcp/pr-evidence` with a small base64 text file and `public=false`.
3. Call `get_evidence` and confirm it returns a presigned URL.
4. Delete the evidence row with `delete_evidence`.

Do not upload production secrets, raw tokens, or customer data as evidence.

## Rollback

For a bad R2 credential rollout:

1. Revert the R2 values in Infisical `prod`.
2. Sync `neura-api` using the native integration or `scripts/sync-secrets-to-railway.sh --service=neura-api`.
3. Recheck `/mcp/pr-evidence/ready`.

For a broken database migration:

1. Stop write traffic to the MCP endpoints if possible.
2. Restore the Postgres schema from backup or apply a reviewed forward fix.
3. Re-run the migration runner to confirm the `schema_migrations` state.

## Validation History

- 2026-05-20: R2 bucket `neura-agent-workbench` was provisioned, credentials were added to Infisical `prod`, and a list/put/delete probe confirmed the S3-compatible path.

## Escalation

* **SEV-1 trigger**: R2 credentials confirmed exposed. Page Abhirup; route to [`secret-rotation`](secret-rotation.md).
* **SEV-2 trigger**: pr-evidence/agent-memory readiness `degraded` for >1 hour. Route to [`smoke-mcp-tools`](smoke-mcp-tools.md) to identify the DB vs R2 failure axis.
* **Code ownership**: storage boundary at `src/neura/agent_workbench/storage.py` and `src/neura/storage/s3.py`; owned by `platform`.
* **Related**: [`infisical-railway-sync`](infisical-railway-sync.md), [`smoke-mcp-tools`](smoke-mcp-tools.md).
