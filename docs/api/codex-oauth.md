---
doc_id: api.codex-oauth
title: Codex OAuth Router — /api/codex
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
human_summary: 'Reference for /api/codex: per-user Codex OAuth status, token submission,
  refresh. Codex tokens land in user_chatgpt_tokens.'
machine_summary: FastAPI router at /api/codex; per-user session auth; persists OpenAI/Codex
  bearer + refresh tokens to user_chatgpt_tokens with JWT claim decoding for expiry.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- agents
- codex
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.user-chatgpt-tokens
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.codex
disclosure_group: reference
source_paths:
  md: docs/api/codex-oauth.md
  html: docs/api/codex-oauth.html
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

# Codex OAuth Router — /api/codex

> **Companion HTML:** [codex-oauth.html](codex-oauth.html)

Per-user OpenAI / Codex token management. Persists bearer + refresh tokens to
`user_chatgpt_tokens` and decodes JWT claims to compute expiry.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/codex` |
| Source | [`src/neura/server/api_codex_oauth.py`][src] |
| Auth | per-user session |
| Audience | engineer |

## Routes (typical surface)

- `GET /api/codex/status` — show whether caller has bound tokens + expiry.
- `POST /api/codex/token` — submit a token + refresh (returned by Codex CLI flow).
- `POST /api/codex/refresh` — force refresh against OpenAI.
- `DELETE /api/codex/disconnect` — drop the caller's row.

Consult [source][src] for exact decorators.

## Schemas

- `CodexOAuthStatusResponse` — `connected`, `expires_at`, `model_default`.
- `CodexTokenSubmitRequest` — `access_token`, `refresh_token`, optional `id_token`.
- `CodexTokenRefreshRequest` — refresh-trigger payload.

`_decode_jwt_claims` parses the JWT payload without verifying signature (signature
verification happens on use against OpenAI's servers).

## Failure modes

- `401` — session missing.
- `400` — submitted token is malformed (cannot decode JWT).
- `502` — refresh upstream failure.

## Backing table

- `user_chatgpt_tokens` — see [`encyclopedia/db/user-chatgpt-tokens.md`](../encyclopedia/db/user-chatgpt-tokens.md).

## Related

- [Codex backend](../reference/agents/codex.md) — agent backend that consumes these tokens.

[src]: ../../src/neura/server/api_codex_oauth.py

