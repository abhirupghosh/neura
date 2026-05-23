---
doc_id: architecture.security
title: "Security Architecture"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of auth + tenancy — Better Auth, per-user tokens, RLS, HMAC, secret management."
machine_summary: "Two auth surfaces: NextAuth-bridged human sessions (auth_routes.py login + bcrypt + role) and bearer-token MCP gate (mcp_auth.py classifying shared API_AUTH_TOKEN vs per-user Better Auth tokens). Tenant isolation via Postgres RLS on app.current_tenant_id GUC. Secrets via Infisical."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- architecture
- security
- auth
- tenant-isolation
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  governed_by:
  - decisions.0004-better-auth-and-per-user-tokens
  - decisions.0005-postgres-with-rls-for-multitenancy
  - decisions.0014-infisical-secrets-management
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.tenant-context-propagation
  - architecture.mcp-transport
  - encyclopedia.auth
recommended_next_docs:
- architecture.tenant-context-propagation
- encyclopedia.auth
- architecture.deployment
disclosure_group: reference
source_paths:
  md: docs/architecture/security.md
  html: docs/architecture/security.html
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
order: 11
summary: "Architecture of auth and tenancy — Better Auth, per-user tokens, RLS, secret rotation."
---

# Security Architecture

> **Companion HTML:** [security.html](security.html)

Neura has two auth surfaces and one isolation boundary. Humans
authenticate via NextAuth (frontend) → POST `/api/auth/login` → bcrypt
+ session cookie; remote agents authenticate via bearer tokens
classified by [`mcp_auth.py`][mcp_auth] per [ADR-0004][adr4]. Tenant
isolation rests on Postgres RLS keyed on the
`app.current_tenant_id` GUC per [ADR-0005][adr5]. Secrets live in
Infisical, not `.env`, per [ADR-0014][adr14].

## Components

| Component | Source | Purpose |
|---|---|---|
| `auth_router.login` | [`server/auth_routes.py`][auth_routes] | NextAuth credentials provider target; bcrypt verify; returns `(id, email, role, api_token)`. |
| `User` + `UserRepository` | [`db/repositories/user_repo.py`][user_repo] | Postgres users table — bcrypt password, role (`admin` / `agent`), `api_token`. |
| `resolve_neura_user_id` | [`auth/resolve_user.py`][resolve_user] | Slack-user → Neura user_id mapping. |
| `BearerAuthASGIMiddleware` | [`server/mcp_auth.py`][mcp_auth] | Classifies bearer into `shared` (matches `API_AUTH_TOKEN`) vs `user` (Better Auth resolved). |
| `authorize_write_or_raise` | [`server/mcp_auth.py`][mcp_auth] | Per-tool gate — refuses writes from non-user identities. |
| `HMACMiddleware` | [`server/middleware.py`][mw] | Webhook payload signature verification (GitHub + Linear). |
| `IPAllowlistMiddleware` | [`server/middleware.py`][mw] | GitHub source-IP allowlist + custom CIDRs. |
| `TenantContextMiddleware` | [`server/middleware.py`][mw] | Resolves `request.state.tenant_id` (defaults to `platform`). |
| `tenant_scope` / `with_tenant` | [`db/tenant_context.py`][tenant_ctx] | Transaction-local GUC binding for RLS. |
| RLS migration | [`db/migrations/versions/029_org_brain_rls.py`][rls_migration] | `ENABLE ROW LEVEL SECURITY` + `FORCE` on org-brain tables. |
| Infisical client | external | Secret injection at deploy + local `infisical run --`. |
| `redact` | [`observability/langfuse.py`][lf] | Strips secret-keyed fields before tracing. |
| Auth-server (separate process) | [`auth-server/`][auth_server] | Standalone Better Auth service (TypeScript); shares Postgres DB. |

## Data flow

```
Human                                                       Remote agent
  │                                                              │
  │ frontend (NextAuth)                                          │
  ▼                                                              ▼
POST /api/auth/login (email + password)              POST /mcp/<server>
  │  bcrypt compare against users.password                      │
  │  returns {id, email, role, api_token}                       │
  ▼                                                              ▼
NextAuth session cookie (secure, https-only)         Bearer token (shared OR user)
  │                                                              │
  ▼                                                              ▼
GET /api/chats/* with Cookie                  BearerAuthASGIMiddleware
  │  TenantContextMiddleware                          │ classify_bearer
  │  request.state.tenant_id = "platform"             │   ├─ token == API_AUTH_TOKEN → shared
  ▼                                                   │   └─ resolve via Better Auth → user
ChatAgent.run                                          ▼
  │  with_tenant(pool, "platform"):                FastMCP tool
  │    SET LOCAL app.current_tenant_id              │ authorize_write_or_raise(scope) on writes
  │    RLS-scoped queries                            ▼
  ▼                                              asyncpg, tenant-scoped via with_tenant
Postgres (RLS-enforced)                         Postgres (same RLS layer)
```

## Lifecycle

1. **Secret resolution.** At every container start, Infisical injects
   secrets into the env per `.infisical.json`. The app never reads
   `.env` in production.
2. **Login.** Frontend POSTs to `/api/auth/login`; password verified
   bcrypt-style against the users table; the response carries an
   `api_token` (the user's persistent Better Auth bearer).
3. **Browser session.** NextAuth holds the cookie; frontend proxy
   attaches the user's bearer on backend calls.
4. **MCP request.** `BearerAuthASGIMiddleware` classifies on every
   request — no caching beyond the per-request scope.
5. **Write gate.** Tools that mutate state call
   `authorize_write_or_raise(scope)` early; shared-token callers get a
   structured 403 (`MCPToolError("auth:write_denied")`).
6. **RLS enforcement.** `with_tenant(pool, tenant_id)` opens a
   transaction and sets `app.current_tenant_id`. Postgres rejects rows
   not matching the GUC. Tests pin the policy in
   `tests/db/test_org_brain_rls_migration.py`.
7. **Audit + redaction.** `redact` strips secret-named fields before
   any payload hits Langfuse; structlog config does the same for logs.

## Failure modes

- **Bearer leaked to logs.** Mitigated by `redact`'s
  `_SECRET_KEY_SUFFIXES` matching `_token` and `authorization`. New
  bearer-shaped fields must include a recognized suffix or be added to
  `_SECRET_KEY_NAMES`.
- **Forgotten `with_tenant` wrap.** RLS policy fails closed — query
  returns `[]`. Detected in integration tests; mitigated by repository
  helpers that bake `_execute_scoped`.
- **Shared token reused across tenants.** `API_AUTH_TOKEN` is
  workspace-wide; per-tenant isolation depends on the tenant_id
  middleware. v1 is single-tenant (`platform`); multi-tenant adoption
  requires per-tenant API tokens.
- **Bcrypt cost too low after CPU upgrade.** Seed users use cost 12;
  re-hash on next login if upgraded.
- **Webhook secret rotation breaks delivery.** GitHub re-signs from
  the new secret immediately; in-flight retries fail. Mitigation: dual
  secrets supported in `HMACMiddleware` (accepts either if both set).
- **Slack signing secret rotation.** Slack rejects after the change
  window; Slack mount logs `slack.signature_invalid`. Mitigation: same
  dual-secret pattern.
- **MCP write with shared token.** `authorize_write_or_raise` rejects
  with structured error. Test surface: `tests/test_mcp_auth.py`.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `API_AUTH_TOKEN` | Infisical | `""` | Shared bearer for read-only MCP. |
| `DATABASE_URL` | Infisical | required | Postgres connection. |
| `GITHUB_WEBHOOK_SECRET` | Infisical | required | GitHub HMAC. |
| `LINEAR_WEBHOOK_SECRET` | Infisical | `""` | Linear HMAC. |
| `SLACK_SIGNING_SECRET` | Infisical | `""` | Slack Bolt signature verify. |
| `ALLOWED_IPS` | env | `""` | Extra CIDRs in `IPAllowlistMiddleware`. |
| `users.role` | DB | `agent` | Either `admin` or `agent`. |

## Governing decisions

- [ADR-0004 — Better Auth + per-user tokens][adr4]
- [ADR-0005 — Postgres + RLS for multi-tenancy][adr5]
- [ADR-0014 — Infisical secrets management][adr14]

## References

- Tenant scoping: [`tenant-context-propagation.md`](tenant-context-propagation.md)
- MCP gate: [`mcp-transport.md`](mcp-transport.md)
- Encyclopedia: [`../encyclopedia/auth.md`](../encyclopedia/auth.md)
- Runbook: [`../runbooks/rotate-secrets.md`](../runbooks/rotate-secrets.md)

[mcp_auth]: ../../src/neura/server/mcp_auth.py
[auth_routes]: ../../src/neura/server/auth_routes.py
[user_repo]: ../../src/neura/db/repositories/user_repo.py
[resolve_user]: ../../src/neura/auth/resolve_user.py
[mw]: ../../src/neura/server/middleware.py
[tenant_ctx]: ../../src/neura/db/tenant_context.py
[rls_migration]: ../../src/neura/db/migrations/versions/029_org_brain_rls.py
[lf]: ../../src/neura/observability/langfuse.py
[auth_server]: ../../auth-server/
[adr4]: ../decisions/0004-better-auth.md
[adr5]: ../decisions/0005-postgres-rls.md
[adr14]: ../decisions/0014-infisical-secrets.md
