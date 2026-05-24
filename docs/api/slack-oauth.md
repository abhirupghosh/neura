---
doc_id: api.slack-oauth
title: Slack OAuth Router — /api/slack
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: 'Reference for /api/slack: per-user Slack OAuth flow plus admin-configurable
  client credentials. Auth tokens land in user_slack_tokens; admin config in slack_oauth_config.'
machine_summary: FastAPI router at /api/slack; bearer or session auth (admin endpoints
  require admin role); OAuth start/callback/disconnect plus admin config CRUD; reads
  from slack_oauth_config / user_slack_tokens.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- slack-integration
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.slack-oauth-config
  - encyclopedia.db.user-slack-tokens
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.mcp.consumed-slack
  - reference.flows.slack-mention
disclosure_group: reference
source_paths:
  md: docs/api/slack-oauth.md
  html: docs/api/slack-oauth.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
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

# Slack OAuth Router — /api/slack

> **Companion HTML:** [slack-oauth.html](slack-oauth.html)

Per-user Slack OAuth. Two routers — an authenticated one for status, authorize start,
disconnect, and admin config; a public one for the OAuth callback Slack POSTs back to.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/slack` |
| Source | [`src/neura/server/api_slack_oauth.py`][src] |
| Auth | session (status/authorize/disconnect); admin (admin/config); public (callback) |
| Audience | engineer |

## Routes

Authenticated:

- `GET /api/slack/oauth/status` — show whether the caller has a bound Slack token.
- `GET /api/slack/oauth/authorize` — build the redirect URL for the Slack OAuth flow.
- `DELETE /api/slack/oauth/disconnect` — drop the caller's `user_slack_tokens` row.
- `GET /api/slack/admin/config` — read admin OAuth client config (admin only).
- `PUT /api/slack/admin/config` — upsert admin OAuth client config (admin only).
- `GET /api/slack/channels` — list channels readable to the caller's bound token.

Public:

- `GET /api/slack/oauth/callback` — Slack-driven callback that exchanges code → token,
  persists into `user_slack_tokens`, redirects back to the frontend.

## Schemas

- `SlackOAuthStatusResponse` — `connected`, `team_id`, `team_name`.
- `SlackOAuthAuthorizeResponse` — `authorize_url`, `state`.
- `SlackAdminConfigRequest` / `Response` — client_id, client_secret (write-only), default scopes.
- `SlackChannelResponse` — channel id, name, is_member, is_private.

## Failure modes

- `401` — session missing on protected routes.
- `403` — non-admin calling admin endpoint.
- `404` — caller has no bound Slack token; OR channel not visible.
- `502` — Slack upstream error.

## Backing tables

- `slack_oauth_config` — admin client credentials.
- `user_slack_tokens` — per-user bot/user tokens.

[src]: ../../src/neura/server/api_slack_oauth.py

