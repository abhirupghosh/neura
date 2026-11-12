---
doc_id: runbooks.router
title: "Runbooks — How-To Procedures"
section: runbooks
type: index
doc_kind: encyclopedia_index
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-10'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Agent router for docs/runbooks/. Indexes operational procedures with a "Read when..." column so agents pick the right runbook without scanning files.
machine_summary: Agent router for docs/runbooks/ indexing deploy, rollback, secret rotation, RLS verification, mobile E2E, Greptile review, Langfuse debugging, MCP smoke tests, preview-env seeding, migration rollback, infrastructure setup, and unified intelligence activation procedures.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- docs-governance
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.012-documentation-overhaul
disclosure_group: reference
source_paths:
  md: docs/runbooks/CLAUDE.md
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
  summary: Rewrote router with full "Read when..." table for all 17 runbooks during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-16'
  author: codex
  change_type: updated
  summary: Added the unified intelligence activation runbook to the operator router.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: Added the native session object cleanup and async finalize runbook.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: Added the native session version-two release runbook.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Runbooks — How-To Procedures

> **Read when:** an agent or engineer needs to navigate or file work under `docs/runbooks/`.

Neura's operational runbooks. Each follows the 4-section template (Scope / Alert-signal / Severity / Cause-per-flavor + Recovery / Escalation / Changelog). Per-runbook SQL pins tenant via `SET LOCAL app.current_tenant_id` where the query is tenant-scoped.

## Files in this directory

### Deploy and release

| Doc | Read when… |
|---|---|
| [production-deploy.md](production-deploy.md) | You're shipping a release to Railway production via `scripts/deploy-production.sh`. |
| [production-rollback.md](production-rollback.md) | A deploy degraded production and you need to revert (Railway redeploy / git revert / point-in-time restore). |
| [migration-rollback.md](migration-rollback.md) | An Alembic migration failed mid-apply, or you need to undo a destructive schema change. |
| [greptile-review-loop.md](greptile-review-loop.md) | You just pushed a PR and need to drive Greptile to >= 4/5 before tagging a human reviewer. |
| [native-session-v2-release.md](native-session-v2-release.md) | You're releasing (or rolling back) the native-session version-two transport: migrations 083/084, API then worker, readiness, CLI bundle, installer, backfill. |

### Infrastructure and secrets

| Doc | Read when… |
|---|---|
| [infisical-railway-sync.md](infisical-railway-sync.md) | A Railway service is missing an env var, or you need to propagate an Infisical change. |
| [secret-rotation.md](secret-rotation.md) | You're rotating an API token, webhook secret, or per-user Neura bearer (scheduled or emergency). |
| [agent-workbench-r2-setup.md](agent-workbench-r2-setup.md) | You're provisioning or repairing the Cloudflare R2 + Infisical setup for Agent Workbench evidence uploads. |
| [native-session-object-cleanup.md](native-session-object-cleanup.md) | Native session finalize is stuck, the `employee-sessions/` cleanup jobs report failures, or someone proposes an R2 lifecycle rule for that prefix. |
| [railway-postgres-cutover.md](railway-postgres-cutover.md) | You're wiring or operating Neura's Postgres / pgvector deployment on Railway. |
| [railway-private-networking.md](railway-private-networking.md) | You're switching server-side frontend-to-backend traffic to Railway private networking or measuring before/after latency. |
| [unified-intelligence-activation.md](unified-intelligence-activation.md) | You're enabling or rolling back Neura intelligence, memory, source refresh, Slack controls, schedule adoption, or schedule handoff. |

### Database operations

| Doc | Read when… |
|---|---|
| [rls-verification.md](rls-verification.md) | You need to confirm row-level security policies are active and correctly scoped on tenant tables. |
| [seed-preview-postgres.md](seed-preview-postgres.md) | A preview env needs default users, an agent-slot user, or a production-replay seed. |
| [ingest-events-retention.md](ingest-events-retention.md) | The `ingest_events` retention cron reports failures or caps, or the table needs its disk space returned with `VACUUM FULL` / `pg_repack`. |
| [railway-preview-postgres-seeding.md](railway-preview-postgres-seeding.md) | You're running the production-dump-and-restore flow into a preview Postgres. |

### Preview environments

| Doc | Read when… |
|---|---|
| [railway-preview-envs.md](railway-preview-envs.md) | A PR's preview env is failing healthchecks, or you need to understand degraded-mode boot. |

### Webhook gateway (Hookdeck)

| Doc | Read when… |
|---|---|
| [hookdeck-preview-webhooks.md](hookdeck-preview-webhooks.md) | Webhook traffic isn't reaching a PR preview, you're provisioning the gateway topology (`scripts/hookdeck_gateway.py`), or you need the trust-path / side-effect posture. |
| [notion-webhooks.md](notion-webhooks.md) | You're activating the Notion webhook subscription (verification-token dance), rotating its secret, or Notion page events aren't ingesting. |

### Testing and validation

| Doc | Read when… |
|---|---|
| [agent-e2e-testing.md](agent-e2e-testing.md) | A PR touches frontend, chat, auth, or any user-visible flow and needs browser E2E evidence. |
| [mobile-e2e-execution.md](mobile-e2e-execution.md) | You're running the Playwright mobile suite locally, or interpreting a CI `mobile-e2e` failure. |
| [smoke-mcp-tools.md](smoke-mcp-tools.md) | You need to verify all three hosted MCP servers (design-system, pr-evidence, agent-memory) post-deploy. |

### Observability

| Doc | Read when… |
|---|---|
| [langfuse-debugging.md](langfuse-debugging.md) | You're debugging a chat run, score, or trace via Langfuse — or chasing a secret-in-trace SEV-1. |

### Docs operations

| Doc | Read when… |
|---|---|
| [docs-ci-gate.md](docs-ci-gate.md) | The `docs` job in CI is red, or you need to recover from frontmatter drift (`uv run neura docs check` / `docs new`). |

## Filing rules

- Numbered recovery steps; each step states the expected observation.
- Section order: Scope, Alert / signal, Severity, Cause (per flavor) + Recovery, Escalation, Changelog.
- Group by area if a surface has multiple runbooks (e.g., `runbooks/salesforce/` in pepper).
- Every `SET LOCAL app.current_tenant_id` pin precedes the tenant-scoped SQL it gates.
- `disclosure_group: procedure` on every runbook; `reference` only on this router; `overview` only on `_template.md`.

## Severity conventions

- **SEV-1** — page on-call (Abhirup), `#eng-incidents`, GitHub Issue within 1 hour, postmortem within 7 days. Triggered by data corruption / RLS bypass / both api+auth down / secret confirmed public / partial-apply migration.
- **SEV-2** — notify the relevant owner (merge author for deploy issues, PR author for migration issues). One critical service degraded.
- **SEV-3** — fix forward; no paging.

## Related

- [Architecture root](../architecture/CLAUDE.md)
- [Reference root](../reference/CLAUDE.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)
- [Runbook template](_template.md)
