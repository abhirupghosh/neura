---
doc_id: api.auth
title: Auth Router — Better Auth surface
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
human_summary: 'Reference for the Better Auth surface: /api/auth/login plus the proxied
  Better Auth handler endpoints. Session cookies and per-user bearer tokens originate
  here.'
machine_summary: FastAPI router for /api/auth/login (bcrypt-checked) plus Better Auth
  handler mounted under /api/auth/*; issues session cookies; downstream routes use
  session OR bearer.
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
  - api.me
disclosure_group: reference
source_paths:
  md: docs/api/auth.md
  html: docs/api/auth.html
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

# Auth Router — Better Auth surface

> **Companion HTML:** [auth.html](auth.html)

Better Auth surface plus the bcrypt `/api/auth/login` endpoint. Issues session
cookies; downstream routers accept session OR bearer.

## Mount

| Field | Value |
|---|---|
| Prefix | none (paths absolute under `/api/auth/...`) |
| Source | [`src/neura/server/auth_routes.py`][src] |
| Auth | public for `/login`; session-issuing for everything else |
| Audience | engineer |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/auth/login` | public | [`login`][r1] |
| `*` | `/api/auth/...` (Better Auth handler) | proxied | mounted by [`auth_handler`][handler] |

`POST /api/auth/login` accepts `{email, password}` and returns
`LoginResponse` (success + session-cookie set). Passwords are bcrypt-checked against
the `users.password_hash` column.

## Schemas

- `LoginRequest` — `email`, `password`.
- `LoginResponse` — `success`, `user_id`, `email`, optional `error`.

## Failure modes

- `401` — invalid email/password.
- `429` — rate-limit (per-IP / per-email).
- `5xx` — Better Auth handler upstream error.

## Governing decisions

- [ADR-0004 — Better Auth + per-user tokens](../decisions/0004-better-auth.md)

## Related

- [Me API](me.md) — per-user token mint/revoke (post-login).

[src]: ../../src/neura/server/auth_routes.py
[r1]: ../../src/neura/server/auth_routes.py#L31
[handler]: ../../src/neura/server/auth.py

