---
doc_id: decisions.0004-better-auth-and-per-user-tokens
title: 0004. Better Auth + Per-User Tokens
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Browser users authenticate via Better Auth (magic-link + credentials)
  running in the standalone auth-server. Programmatic clients (agents, scripts, MCP
  callers) authenticate via per-user API tokens stored in users.api_token, verified
  by the shared bearer-auth middleware. The same bearer can be used for browser-equivalent
  privileges on MCP write endpoints.
machine_summary: Two-track auth. Track 1 — Better Auth on auth-server (Next.js subapp)
  handles browser sessions via magic link and credentials; cookies proxied through
  frontend /api/auth/*. Track 2 — per-user API tokens stored on users.api_token; bearer
  middleware (src/neura/server/mcp_auth.py) accepts shared API_AUTH_TOKEN (reads)
  or per-user token (writes). Login endpoint POST /api/auth/login returns api_token
  alongside session.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- auth
- mcp
- frontend
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0005-postgres-with-rls-for-multitenancy
  - decisions.0001-agent-workbench-mcp
disclosure_group: decisions
source_paths:
  md: docs/decisions/0004-better-auth-and-per-user-tokens.md
  html: docs/decisions/0004-better-auth-and-per-user-tokens.html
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
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — Better Auth on auth-server for browser sessions; per-user
    API tokens on users.api_token for programmatic and MCP callers; shared bearer
    middleware mediates both.
  content_changed: true
  reviewers: []
  related_pr: null
order: 40
summary: Architecture decision — Better Auth handles browser sessions, per-user API
  tokens handle programmatic and MCP traffic.
---

# 0004. Better Auth + Per-User Tokens

> **Companion HTML:** [0004-better-auth-and-per-user-tokens.html](0004-better-auth-and-per-user-tokens.html)

- Status: accepted
- Decision date: 2025-12 (per-user API tokens, commit `cd3c0dc`); Better Auth landed Q1 2026
- Deciders: @abhirup
- Historical ticket: none (predates ticket tracking)
- Shipped surface: `src/neura/server/auth_routes.py`, `src/neura/server/mcp_auth.py`, `auth-server/` (standalone Next.js), `frontend/src/lib/auth/`

## Context

Neura has three categories of callers that need to prove identity:

1. **Humans in a browser** — operators driving the Next.js frontend (projects, chat, design system IDE).
2. **Agents in CI / on developer machines** — Claude Code, Codex CLI, curl scripts calling Neura's MCP endpoints and HTTP API.
3. **Internal services** — flows, webhooks, background workers calling each other in-process or over loopback.

The constraints are real and disjoint:

- Browser users want passwordless flows (magic links) and a session cookie that persists across page loads. NextAuth via credentials provider is fine, but credentials alone is hostile UX for human users.
- Agents want a bearer token that's stable, copy-pasteable into `~/.config/claude-code/`, and tied to a specific user (so audit trails attribute MCP writes to a person).
- Internal services want a shared secret that doesn't tie any single user's identity to a webhook payload.

A single auth mechanism cannot serve all three well. We need browser-shaped cookies AND programmatic-shaped bearers, and the bearer needs both a "shared service token" mode and a "per-user identity token" mode.

## Decision

Neura runs a two-track auth model. Browser sessions are managed by **Better Auth** (running in the standalone `auth-server/` Next.js subapp). Programmatic and MCP callers use **per-user API tokens** stored on `users.api_token`, verified by the shared bearer-auth middleware. Read-scope MCP endpoints additionally accept the shared `API_AUTH_TOKEN` env var as a service identity.

### §1 — Better Auth on the standalone auth-server (browser track)

Auth is not run inside the FastAPI backend. A separate Next.js subapp (`auth-server/`) runs Better Auth with the magic-link and credentials plugins. The Next.js frontend (`frontend/`) proxies `/api/auth/*` to the auth-server so that Better Auth's secure cookies are set on the frontend's origin. Frontend code calls `createAuthClient` from `better-auth/react` ([`frontend/src/lib/auth/client.ts`][auth-client]) and `auth()` server-side via [`frontend/src/lib/auth/server.ts`][auth-server].

### §2 — Per-user API tokens (programmatic track)

Every row in the `users` table has an `api_token` column (random URL-safe string, set at user creation, rotatable by the user). Login at `POST /api/auth/login` ([`src/neura/server/auth_routes.py`][login-route]) accepts `email` + `password`, validates against the bcrypt hash in `users.password_hash`, and returns `{id, email, name, role, api_token}`. The token is the value the user copies into agent config.

### §3 — Shared bearer middleware mediates both token kinds

[`src/neura/server/mcp_auth.py`][mcp-auth] is the single authority for bearer-token verification across MCP routes and protected API routes. The verification cascade:

1. **Shared token (read scope only).** `hmac.compare_digest(token, settings.API_AUTH_TOKEN)` — constant-time compare against the env var. Grants read access to all MCP `list_*` / `search_*` / `get_*` tools. Used by internal services and read-only agent scripts.
2. **Per-user token (read + write scope).** Async lookup via `UserRepository.get_by_api_token(token)`. Returns the user record; downstream code reads `user.id` for audit columns (`created_by`, `updated_by`) and tenant pinning.

Write-scope MCP tools call `authorize_write_or_raise()` which **rejects the shared token** with `write_requires_user_token`. This ensures every mutation has a user identity attached, never just "service did it".

### §4 — Cookies and bearers do not cross

The browser session cookie (Better Auth) is never accepted on MCP routes. The API bearer is never accepted on the frontend's auth proxy. The Next.js frontend's server-side calls to Neura backend use a backend-only fetcher that injects the calling user's `api_token` (retrieved from the Better Auth session). The user never sees the token in their browser unless they explicitly visit `/account/api-token`.

### §5 — Seed users for admin and agent bootstrap

Three seed users land via Alembic migration `005_seed_users` (see `CLAUDE.md` § Seed Users). Each has a stable `api_token` regenerated by `scripts/seed_users.py --reset`. The `agent@abhirupghosh.com` user is the default identity for the `agent` slot, used by orchestrator runs and PRD pipelines so writes carry an identity even when no human is in the loop.

## Consequences

### Positive

- Browser users get magic-link UX without password fatigue.
- Programmatic callers get a stable copy-pasteable token tied to a user — every MCP write has an audit identity.
- The two-track model means the breach radius of a leaked API token is one user's write privileges, not browser session hijack of all users.
- Internal services can use the shared token for read-only inter-service calls without minting a user.

### Negative

- Two auth systems means two sets of tokens, two sets of rotation procedures, two failure modes to monitor.
- The auth-server is a third Railway service to deploy and manage alongside `neura-api` and `frontend`.
- The API token is bearer-form (not OAuth-style PoP) — possession equals access. Mitigated by per-user scope and the requirement to bcrypt-verify the password at login before issuance.

### Neutral

- The `password` column on `users` is kept for the credentials-provider path even though magic-link is the encouraged UX — it's the backstop when a user can't receive email and is required by `POST /api/auth/login`.

## Alternatives considered

1. **NextAuth in the frontend (no separate auth-server).** Rejected because Better Auth's secure cookies must be set by the auth origin, and we want auth deployment and frontend deployment decoupled — auth-server is the source of truth for sessions across multiple frontends (today: one; tomorrow: marketing site, admin app).
2. **OAuth-only (no per-user tokens).** Rejected because copy-pasteable bearer tokens are the lingua franca of MCP client config (Claude Code, Codex CLI, Cursor). OAuth would require a device-code dance that's hostile to scripted agents.
3. **JWT-only (stateless tokens).** Rejected because revocation is structurally hard with JWTs (allowlist defeats the point; denylist requires a per-request DB hit anyway). The `users.api_token` random-token path is one indexed lookup per request and revoke-by-update.

## Implementation outline

1. `auth-server/` runs Better Auth + Drizzle on its own Railway service with its own Postgres schema. Magic links are sent via Resend.
2. Frontend proxies `/api/auth/*` to `auth-server` via Next.js rewrites (`frontend/next.config.ts`).
3. Backend's `POST /api/auth/login` ([`auth_routes.py`][login-route]) is the only endpoint that does not require bearer auth (it issues the bearer). It validates credentials and returns `api_token`.
4. Bearer middleware ([`mcp_auth.py`][mcp-auth]) wraps every route in `/mcp/*` and every protected API route. The `authorize_write_or_raise` helper is called explicitly by tool implementations that mutate state.
5. Migrations: `004_users` creates the users table with `api_token`; `005_seed_users` inserts the three bootstrap accounts; subsequent migrations add columns (role, slot, etc.) but never remove `api_token`.
6. Tests at `tests/test_auth_routes.py`, `tests/agent_workbench/test_auth.py`, `tests/server/test_mcp_auth.py` cover both shared-token and per-user-token paths.

## Superseding note (2026-08)

Self-serve mint/revoke shipped on `/api/me/api-token` (PR #86). That surface is now a collection: hashed rows in `user_api_tokens` (migration `071_user_api_tokens`), up to 10 live tokens per user, listed at `GET /api/me/api-tokens`. `users.api_token` remains a legacy fallback so existing bearers keep working. JWT-only is still rejected for the same revocation reason.

## Open questions

- Per-token scopes and expiry are still out of scope.
- OAuth provider integration for the auth-server (GitHub, Google) would let team members join without password setup; out of scope for this ADR.

[auth-client]: ../../frontend/src/lib/auth/client.ts
[auth-server]: ../../frontend/src/lib/auth/server.ts
[login-route]: ../../src/neura/server/auth_routes.py
[mcp-auth]: ../../src/neura/server/mcp_auth.py
