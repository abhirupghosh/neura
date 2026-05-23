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
human_summary: 'Reference for /api/me: per-user API token state, mint, and revoke.
  Each user holds one rotating per-user bearer used for MCP write surfaces.'
machine_summary: FastAPI router at /api/me; per-user session auth; mints + revokes
  opaque API tokens stored hashed in the users table; bearer is the per-user token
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

Per-user account surface. Today this is the API-token state, mint, and revoke. The
per-user token returned here is what hosted MCP write surfaces require for
mutations — distinct from the shared `API_AUTH_TOKEN`.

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
| `GET` | `/api/me/api-token` | session | [`get_api_token_state`][r1] |
| `POST` | `/api/me/api-token` | session | [`mint_api_token`][r2] |
| `DELETE` | `/api/me/api-token` | session | [`revoke_api_token`][r3] |

Mint returns the **plaintext token once** and persists only the SHA-256 fingerprint
(`_fingerprint`) in the users row. Subsequent `GET` calls return state metadata
(issued_at, last_used_at, fingerprint prefix) — never the token.

## Schemas

- `ApiTokenStateResponse` — `has_token`, `fingerprint_prefix`, `issued_at`, `last_used_at`.
- `ApiTokenMintResponse` — `token` (plaintext, single-use), `fingerprint_prefix`, `issued_at`.
- `ApiTokenRevokeResponse` — `revoked` (bool).

## Failure modes

- `401` — no session cookie OR bearer-only auth (must be session-authenticated).
- `409` — mint called when a token already exists (caller must revoke first or pass `rotate=true` depending on source).

## Governing decisions

- [ADR-0004 — Better Auth + per-user tokens](../decisions/0004-better-auth.md)

## Related

- [Hosted design-system MCP](../reference/mcp/hosted-design-system.md) consumes per-user tokens for writes.
- [Hosted PR-evidence MCP](../reference/mcp/hosted-pr-evidence.md), [Hosted agent-memory MCP](../reference/mcp/hosted-agent-memory.md) — same model.

[src]: ../../src/neura/server/api_me.py
[r1]: ../../src/neura/server/api_me.py#L108
[r2]: ../../src/neura/server/api_me.py#L123
[r3]: ../../src/neura/server/api_me.py#L144

