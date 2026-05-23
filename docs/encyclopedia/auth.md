---
doc_id: encyclopedia.auth
title: "Auth — Glossary"
section: encyclopedia
type: concept
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Glossary for auth — Better Auth, NextAuth bridge, API_AUTH_TOKEN, per-user tokens, RLS, tenant_id, design_system_reader."
machine_summary: "Defines user, session, API_AUTH_TOKEN, per-user bearer, Better Auth, NextAuth credentials provider, RLS, tenant_id GUC, design_system_reader role for the Neura auth subsystem."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- auth
- security
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0004-better-auth-and-per-user-tokens
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.security
  - architecture.tenant-context-propagation
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/auth.md
  html: docs/encyclopedia/auth.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content during Phase 2 PR3 of the docs overhaul (project 012).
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

# Auth — Glossary

> **Companion HTML:** [auth.html](auth.html)

Glossary for auth and tenancy. Code lives in [`src/neura/auth/`][auth]
and [`src/neura/server/auth_routes.py`][auth_routes]. Governed by
[ADR-0004][adr4] (per-user tokens) and [ADR-0005][adr5] (RLS).
Architecture: [`security.md`](../architecture/security.md).

## User

A row in the `users` table — `id` (UUID), `email`, `name`, bcrypt
`password`, `role` (`admin` | `agent`), `api_token`, `slot`. Migration
`005_seed_users` creates three seed users (see root CLAUDE.md).

## Session

A NextAuth credentials session cookie that wraps the user's `api_token`.
The frontend extracts the token and attaches it as `Authorization:
Bearer <token>` on backend calls. Cookies are `secure: true`, so the
frontend must serve over HTTPS in production.

## API_AUTH_TOKEN

A process-wide shared bearer accepted by every hosted MCP server for
**read-only** calls. Lets dashboards, smoke tests, and ops scripts pull
data without per-user provisioning. Write tools reject it via
`authorize_write_or_raise` — see [`mcp_auth.py`][mcp_auth].

## Per-user bearer

The `users.api_token` column holds a long-lived bearer for each user.
Sent as `Authorization: Bearer <token>` on MCP calls; classified by
[`mcp_auth.py`][mcp_auth] as `kind="user"`. The only acceptable
identity for MCP **writes**.

## Better Auth

The standalone TypeScript service in [`auth-server/`][auth_server]. Owns
the magic-link `verification` table and session issuance. Shares the
Postgres DB with the Python app. The Python side reads its tables
directly but doesn't run Better Auth code in-process.

## NextAuth credentials provider

The frontend uses NextAuth with a credentials provider that hits
`POST /api/auth/login` ([`auth_routes.py`][auth_routes]). bcrypt verify
returns the user row; NextAuth signs a session cookie carrying the
`api_token`.

## RLS (Row-Level Security)

Postgres feature enabled on org-brain tables via migration `029`. Policy
predicates compare against `current_setting('app.current_tenant_id',
true)` and (for personal-tier) `current_setting('app.current_owner_user_id',
true)`. Queries outside a `with_tenant` transaction return `[]`. See
[`tenant-context-propagation.md`](../architecture/tenant-context-propagation.md).

## tenant_id

Logical workspace identifier. In v1 always `"platform"`. Stored as a
column on every org-brain table; bound at the connection level via the
GUC `app.current_tenant_id`. `DEFAULT_TENANT_ID` is the constant.

## design_system_reader

A Postgres role with read-only privileges on the design-system schema.
Used by `DESIGN_SYSTEM_DATABASE_URL` for both the backend `/design-system`
API and the frontend build step that pre-renders `tokens.generated.css`.
Never write with this role.

## Failure modes

- **Session cookie over plain HTTP.** NextAuth refuses to set the
  cookie; login appears to succeed but no session lands.
- **Per-user token reused as shared.** Works for reads but rejected on
  writes — `authorize_write_or_raise` only allows the user kind. Tested
  via `tests/test_mcp_auth.py`.
- **bcrypt cost mismatch on seed rotation.** Re-seed with `--reset`
  regenerates hashes; old sessions remain valid until they expire.

## References

- Architecture: [`../architecture/security.md`](../architecture/security.md)
- Tenant scoping: [`../architecture/tenant-context-propagation.md`](../architecture/tenant-context-propagation.md)
- ADR-0004: [`../decisions/0004-better-auth.md`](../decisions/0004-better-auth.md)
- ADR-0005: [`../decisions/0005-postgres-rls.md`](../decisions/0005-postgres-rls.md)

[auth]: ../../src/neura/auth/
[auth_routes]: ../../src/neura/server/auth_routes.py
[mcp_auth]: ../../src/neura/server/mcp_auth.py
[auth_server]: ../../auth-server/
[adr4]: ../decisions/0004-better-auth.md
[adr5]: ../decisions/0005-postgres-rls.md
