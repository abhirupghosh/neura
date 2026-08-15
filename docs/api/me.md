---
doc_id: api.me
title: Me Router — /api/me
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
human_summary: 'Reference for /api/me: list, mint, and revoke personal API tokens.
  Each user may hold up to 10 hashed bearers used for MCP write surfaces.'
machine_summary: FastAPI router at /api/me; per-user session auth; mints + revokes
  opaque API tokens stored hashed in user_api_tokens; bearer is a per-user token
  used by hosted MCP write tools.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- auth
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.users
  governed_by:
  - decisions.0004-better-auth-and-per-user-tokens
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.auth
  - reference.mcp.hosted-design-system
  - reference.mcp.hosted-pr-evidence
  - reference.mcp.hosted-agent-memory
disclosure_group: reference
source_paths:
  md: docs/api/me.md
  html: docs/api/me.html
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

# Me Router — /api/me

> **Companion HTML:** [me.html](me.html)

Per-user account surface. Today this is the API-token collection: list, mint,
and per-token revoke. Any of the user's live tokens can authenticate hosted MCP
write surfaces — distinct from the shared `API_AUTH_TOKEN`.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/me` |
| Source | [`src/neura/server/api_me.py`][src] |
| Auth | per-user session ONLY (`_require_per_user_session`) |
| Audience | engineer |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/me/api-tokens` | session | [`list_api_tokens`][r4] |
| `POST` | `/api/me/api-tokens` | session | [`mint_api_tokens`][r5] |
| `DELETE` | `/api/me/api-tokens/{token_id}` | session | [`revoke_one_api_token`][r6] |
| `GET` | `/api/me/api-token` | session | [`get_api_token_state`][r1] (deprecated) |
| `POST` | `/api/me/api-token` | session | [`mint_api_token`][r2] (deprecated) |
| `DELETE` | `/api/me/api-token` | session | [`revoke_api_token`][r3] (deprecated) |

Mint returns the **plaintext token once** and persists only the SHA-256 hash
in `user_api_tokens`. Subsequent `GET` calls return metadata (name, fingerprint,
issued_at, last_used_at) — never the token. Cap is 10 active tokens per user.

Deprecated singular `POST` mints an *additional* token (it no longer replaces
the previous one). Singular `DELETE` revokes every active token and clears
`users.api_token`. Per-id `DELETE` also clears that leftover column when it
holds the same secret as the revoked hash — otherwise a pre-migration MCP
bearer would keep working after Settings revoke.

## Schemas

- `ApiTokenListResponse` — `tokens[]` (`id`, `name`, `fingerprint`, `issued_at`, `last_used_at`), `max_tokens`.
- `ApiTokenMintResponse` — `token` (plaintext, single-use), `id`, `name`, `fingerprint`, `issued_at`.
- `ApiTokenRevokeResponse` — `revoked` (bool).
- `ApiTokenStateResponse` — deprecated singleton view of the newest token (`exists`, `fingerprint`, `issued_at`).

## Failure modes

- `401` — no session cookie OR bearer-only auth (must be session-authenticated).
- `403` — shared-token caller with no per-user session.
- `404` — `DELETE /api-tokens/{id}` when the id is missing or owned by another user.
- `409` — mint when the user already holds 10 active tokens.

## Governing decisions

- [ADR-0004 — Better Auth + per-user tokens](../decisions/0004-better-auth.md)

## Related

- [Hosted design-system MCP](../reference/mcp/hosted-design-system.md) consumes per-user tokens for writes.
- [Hosted PR-evidence MCP](../reference/mcp/hosted-pr-evidence.md), [Hosted agent-memory MCP](../reference/mcp/hosted-agent-memory.md) — same model.

[src]: ../../src/neura/server/api_me.py
[r1]: ../../src/neura/server/api_me.py
[r2]: ../../src/neura/server/api_me.py
[r3]: ../../src/neura/server/api_me.py
[r4]: ../../src/neura/server/api_me.py
[r5]: ../../src/neura/server/api_me.py
[r6]: ../../src/neura/server/api_me.py

