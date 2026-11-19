---
doc_id: api.router
title: API — Router Reference
section: api
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-18'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/api/. Indexes per-router reference docs and filing
  rules.
machine_summary: Agent router for docs/api/. Indexes per-router reference docs and
  filing rules.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/api/CLAUDE.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: updated
  summary: Indexed github-user.md (act on GitHub as the signed-in user).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-11-11'
  author: cursor-agent
  change_type: updated
  summary: Indexed the outreach leads API reference.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: metadata_backfill
  summary: Flipped CLAUDE.md router to human_reviewed during Phase 2 of docs overhaul.
  content_changed: false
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
# API — Router Reference

> **Read when:** an agent or engineer needs to navigate or file work under `docs/api/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [admin-orchestration.md](admin-orchestration.md) | Reference for the admin orchestration router — PRD-to-PR pipeline controls and a | draft |
| [admin-purge.md](admin-purge.md) | Reference for the /admin/purge router — tenant data purge endpoints for complian | draft |
| [agent-orchestrator.md](agent-orchestrator.md) | Reference for project, ticket, and team board overlay endpoints with summary payload modes. | current |
| [artifacts.md](artifacts.md) | Reference for the /api/artifacts router — agent-produced file/image artifacts at | draft |
| [auth.md](auth.md) | Reference for the Better Auth router — sign-in, sign-up, session, password reset | draft |
| [browser-tests.md](browser-tests.md) | Reference for the /api/browser-tests router — record/replay browser tests with c | draft |
| [chats.md](chats.md) | Reference for the /api/chats router — chat CRUD, message append, streaming SSE,  | draft |
| [cli-sessions.md](cli-sessions.md) | Reference for the /v1/cli-sessions router — token-vended sessions for the agent  | draft |
| [codex-oauth.md](codex-oauth.md) | Reference for the Codex OAuth router — ChatGPT/Codex token vending for the Codex | draft |
| [design-system.md](design-system.md) | Reference for the HTTP /design-system router — read/write surface for canonical  | draft |
| [devin.md](devin.md) | Reference for the /api/devin router — Devin agent session creation and status po | draft |
| [entities.md](entities.md) | Reference for the /entities router — org-brain entity CRUD, identity resolution, | draft |
| [github-app.md](github-app.md) | Reference for the /api/github-app router — installation events, repository scopi | draft |
| [github-user.md](github-user.md) | Reference for /api/github-user: act on GitHub as the signed-in user (approve, comment, resolve, merge) via GitHub App user tokens. | current |
| [github-prs.md](github-prs.md) | Reference for cached GitHub PR list, detail, summary projection, cursor, and comment pagination endpoints. | current |
| [leads.md](leads.md) | Reference for /api/leads — shared outreach leads, touches, links, and named lists. | current |
| [linear.md](linear.md) | Reference for the /api/linear router — Linear OAuth callbacks, ticket linkage, w | draft |
| [me.md](me.md) | Reference for the /api/me router — current-user profile, token operations, setti | draft |
| [project-members.md](project-members.md) | Reference for the project-members sub-router — adding, removing, role assignment | draft |
| [projects.md](projects.md) | Reference for the /api/projects router — project CRUD, integrations, scoping. | draft |
| [slack-oauth.md](slack-oauth.md) | Reference for the Slack OAuth router — install/uninstall, token storage, workspa | draft |
| [webhook-github.md](webhook-github.md) | Reference for the GitHub webhook — HMAC-verified payloads, flow dispatch. | draft |
| [webhook-linear.md](webhook-linear.md) | Reference for the Linear webhook — HMAC-verified payloads, ticket-event dispatch | draft |

## Filing rules

- One `.md` per FastAPI router under `src/neura/server/api_*.py`.
- Webhook receivers (HMAC-verified) live here too — see `webhook-github.md`, `webhook-linear.md`.
- The MCP-hosted surfaces (`/mcp/design-system`, `/mcp/pr-evidence`, `/mcp/agent-memory`) live under `reference/mcp/` because they are not HTTP-CRUD routes.

## Related

- [Architecture overview](../architecture/overview.md)
- [Reference root](../reference/CLAUDE.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)
