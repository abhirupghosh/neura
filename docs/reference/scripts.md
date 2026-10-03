---
doc_id: reference.scripts
title: Scripts Directory
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-03'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: 'Operational scripts under scripts/: deploy, seed users, smoke MCP,
  sync secrets to Railway, agent runtime helpers, perf baselines.'
machine_summary: Scripts inventory under scripts/; covers deploy/health/agent-env/agent-pre-pr-check,
  check-railway-watch-patterns, export-deployment-status-evidence,
  seed_users/reset_password/user-api-token, smoke-mcp-tools,
  sync-secrets-to-railway, perf_baseline, backfill, phase3_official_e2e,
  test-frontend, setup, check-docs-parity, slack-reconsent-url, run-prd,
  seed-preview-postgres-from-production.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- ops
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.config
disclosure_group: reference
source_paths:
  md: docs/reference/scripts.md
  html: docs/reference/scripts.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-09-21'
  author: admin-gates-role-header
  change_type: updated
  summary: Noted that the Phase 3 e2e harness needs a pre-granted admin identity now
    that X-User-Role no longer grants privilege.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Added the Railway watch-pattern verifier to the operational scripts inventory.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Added the deployment status evidence exporter to the operational scripts inventory.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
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
---
- date: '2026-10-03'
  author: claude
  change_type: updated
  summary: check-docs-parity row no longer mentions neura docs index check, which was removed on 2026-10-03.
  content_changed: true
  reviewers: []
  related_pr: null

# Scripts

> **Companion HTML:** [scripts.html](scripts.html)

Operational scripts under [`scripts/`][dir]. Most assume an Infisical-injected env
(`infisical run -- ./scripts/foo.sh`) or a populated `.env`.

## Deploy / ops

| Script | Purpose |
|---|---|
| [`agent-deploy.sh`][agent-deploy] | Deploy an agent instance (Railway service per slot). |
| [`agent-env.sh`][agent-env] | Set up env vars + Redis prefix for an agent slot. |
| [`agent-pre-pr-check.sh`][agent-pre-pr] | Pre-PR gates (ruff, pytest, mypy where configured). |
| [`check-railway-watch-patterns.py`][railway-watch] | Compare changed files to a Railway config's watch patterns to prove whether a service should deploy. |
| [`deploy.sh`][deploy] | Generic deploy entry. |
| [`deploy-production.sh`][deploy-prod] | Production-specific deploy. |
| [`docker-entrypoint.sh`][docker] | Container entrypoint — runs migrations then starts uvicorn. |
| [`export-deployment-status-evidence.py`][deploy-evidence] | Convert GitHub PR status JSON into metadata-only deployment evidence for unified intelligence rollout checks. |
| [`health_check.sh`][health] | One-shot health-check hitting `/health`. |
| [`setup.sh`][setup] | One-time machine bootstrap (uv sync, link agent-skills, etc.). |

## DB / seed

| Script | Purpose |
|---|---|
| [`seed_users.py`][seed-users] | Insert/reset the seed users (admin, test, agent). See [CLAUDE.md](../../CLAUDE.md#seed-users-railway--production-database). |
| [`seed-agent-user.py`][seed-agent] | Insert an agent slot user. |
| [`reset_password.py`][reset-pwd] | Reset a user's bcrypt password. |
| [`user-api-token.py`][user-token] | List, create, or revoke a user's personal API tokens. |
| [`seed-preview-postgres-from-production.sh`][seed-preview] | Bootstrap a preview DB from prod snapshot. |
| [`backfill.py`][backfill] | Ad-hoc backfill helpers. |
| [`sync-secrets-to-railway.sh`][sync-secrets] | Push Infisical secrets to Railway env variables. |

## MCP / integrations

| Script | Purpose |
|---|---|
| [`smoke-mcp-tools.py`][smoke-mcp] | Smoke-test all configured MCP servers. |
| [`slack-reconsent-url.sh`][slack] | Generate the Slack reinstall/reconsent URL. |
| [`check-docs-parity.sh`][docs-parity] | CI helper — runs `neura docs check`, which is enforced by the `docs` job in `.github/workflows/ci.yml` (see [`docs-ci-gate`][docs-ci-gate]). |

## Test / perf

| Script | Purpose |
|---|---|
| [`test-frontend.sh`][test-fe] | Run the frontend e2e suite. |
| [`perf_baseline.py`][perf] | Capture a perf baseline snapshot. |
| [`phase3_official_e2e.py`][phase3] | Phase 3 e2e harness. Admin flows need `NEURA_PHASE3_E2E_USER_ID`/`_USER_EMAIL` pointed at a row that already holds `users.role = 'admin'`. |
| [`check-prerequisites.sh`][prereq] | Verify host has uv, docker, node, etc. |

## Orchestrator

| Script | Purpose |
|---|---|
| [`run-prd.sh`][run-prd] | Drive the autonomous PRD-to-PR pipeline (see `/run-prd` slash command). |

[dir]: ../../scripts/
[agent-deploy]: ../../scripts/agent-deploy.sh
[agent-env]: ../../scripts/agent-env.sh
[agent-pre-pr]: ../../scripts/agent-pre-pr-check.sh
[railway-watch]: ../../scripts/check-railway-watch-patterns.py
[deploy]: ../../scripts/deploy.sh
[deploy-prod]: ../../scripts/deploy-production.sh
[docker]: ../../scripts/docker-entrypoint.sh
[deploy-evidence]: ../../scripts/export-deployment-status-evidence.py
[health]: ../../scripts/health_check.sh
[setup]: ../../scripts/setup.sh
[seed-users]: ../../scripts/seed_users.py
[seed-agent]: ../../scripts/seed-agent-user.py
[reset-pwd]: ../../scripts/reset_password.py
[user-token]: ../../scripts/user-api-token.py
[seed-preview]: ../../scripts/seed-preview-postgres-from-production.sh
[backfill]: ../../scripts/backfill.py
[sync-secrets]: ../../scripts/sync-secrets-to-railway.sh
[smoke-mcp]: ../../scripts/smoke-mcp-tools.py
[slack]: ../../scripts/slack-reconsent-url.sh
[docs-parity]: ../../scripts/check-docs-parity.sh
[docs-ci-gate]: ../runbooks/docs-ci-gate.md
[test-fe]: ../../scripts/test-frontend.sh
[perf]: ../../scripts/perf_baseline.py
[phase3]: ../../scripts/phase3_official_e2e.py
[prereq]: ../../scripts/check-prerequisites.sh
[run-prd]: ../../scripts/run-prd.sh
