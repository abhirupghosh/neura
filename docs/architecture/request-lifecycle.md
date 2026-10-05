---
doc_id: architecture.request-lifecycle
title: "Request Lifecycle"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "End-to-end trace of an inbound request — middleware, dependencies, router, agent dispatch, response."
machine_summary: "HTTP request flow through IPAllowlist → RateLimit → HMAC → TenantContext middleware; router dispatch; AppContext access via request.state.ctx; chat path traces through api_chats.py to ChatAgent and back."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- server
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  governed_by:
  - decisions.0004-better-auth-and-per-user-tokens
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.agent-backends
  - architecture.security
  - architecture.tenant-context-propagation
recommended_next_docs:
- architecture.agent-backends
- architecture.security
- architecture.webhook-fanout
disclosure_group: reference
source_paths:
  md: docs/architecture/request-lifecycle.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Chat turn now calls gateway.chat_completion on the Vercel AI Gateway (ADR-0029).
  content_changed: true
  reviewers: []
  related_pr: null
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
order: 2
summary: "How an HTTP request flows from FastAPI middleware through dependencies, routers, and agent dispatch."
---

# Request Lifecycle

A chat POST that ends in an SSE stream traverses four middleware layers,
one router, a dependency-resolved `AppContext`, a tenant-scoped Postgres
transaction (per [ADR-0005][adr5]), a `ChatAgent` orchestration, an
LLM/agent backend call, optional MCP tool calls, and a streamed
response. The same middleware stack guards webhooks and hosted MCP mounts
— only the auth gate differs at the edge.

## Components

| Component | Source | Purpose |
|---|---|---|
| Starlette ASGI runtime | uvicorn | Drives the request pipeline. |
| `IPAllowlistMiddleware` | [`server/middleware.py`][mw] | Blocks non-GitHub IPs on `/webhook/github`; non-webhook routes pass through. |
| `RateLimitMiddleware` | [`server/middleware.py`][mw] | 60 req/min per IP, in-memory sliding window. |
| `HMACMiddleware` | [`server/middleware.py`][mw] | Verifies `x-hub-signature-256` (GitHub) and `linear-signature` (Linear); rejects on mismatch. |
| `TenantContextMiddleware` | [`server/middleware.py`][mw] | Resolves `request.state.tenant_id` (defaults to `platform` in v1). |
| `BearerAuthASGIMiddleware` | [`server/mcp_auth.py`][mcp_auth] | Mounted around each hosted MCP server; gates by shared `API_AUTH_TOKEN` or per-user Better Auth identity per [ADR-0004][adr4]. |
| `auth_router.login` | [`server/auth_routes.py`][auth_routes] | NextAuth credentials provider target; verifies bcrypt password, returns `(id, email, role, api_token)`. |
| `api_chats` router | [`server/api_chats.py`][api_chats] | `/api/chats` CRUD + `POST /messages` chat turn. |
| `ChatAgent` | [`agents/chat_agent.py`][chat_agent] | Orchestrates LLM call + tool dispatch + grounding metadata. |
| SSE writer | [`server/sse.py`][sse] | Streams `event: token` / `event: tool_call` / `event: done` frames. |
| `AppContext` | [`bootstrap.py`][bootstrap] | Stashed on `app.state.ctx`; accessed via `request.app.state.ctx` in routers. |
| `with_tenant` | [`db/tenant_context.py`][tenant_ctx] | Opens a transaction and binds `app.current_tenant_id` GUC for RLS. |

## Data flow

```
client
  │   POST /api/chats/123/messages
  ▼
[ IPAllowlistMiddleware ]    pass (non-webhook route)
  │
  ▼
[ RateLimitMiddleware ]      check (60/min/ip); 429 on overflow
  │
  ▼
[ HMACMiddleware ]           pass (no webhook signature header)
  │
  ▼
[ TenantContextMiddleware ]  request.state.tenant_id = "platform"
  │
  ▼
[ FastAPI router ]           resolves api_chats.send_message
  │
  ▼
[ dependencies ]             _ctx(request)   → AppContext
                             _user_id(req)   → Better Auth user_id
                             _require_access → load conversation + ACL check
  │
  ▼
[ ChatAgent.run ]            assembles system prompt + tools
  │   ├─ memory.load        (chat/repo/user scope per memory-architecture)
  │   ├─ tool_budget        (LRU evict to fit context per tool-budget)
  │   ├─ gateway.chat_completion (Vercel AI Gateway, GPT-6 Sol/Luna per agent-backends)
  │   ├─ tool calls         (MCP tools per mcp-transport)
  │   └─ langfuse.trace     (per observability)
  │
  ▼
[ chat_renderer ]            assembles ConversationMessageResponse
  │
  ▼
[ SSE stream ]               event: token | tool_call | done
  │
  ▼
client (NextAuth-authenticated frontend or remote agent)
```

For webhooks the leading stack is identical, but the route handler runs
HMAC verification + adapter normalization + `EventRouter.route` instead of
`ChatAgent.run`. See [webhook-fanout.md](webhook-fanout.md) for the
fan-out half.

## Lifecycle

1. **TCP accept** — uvicorn worker accepts the connection.
2. **ASGI scope built** — Starlette constructs `Request` with headers
   and a `state` namespace.
3. **Middleware stack walked outside-in** — registration order in
   `create_app` is `HMAC → RateLimit → IPAllowlist → TenantContext`,
   so execution order (outermost first) is the reverse:
   `IPAllowlist → RateLimit → HMAC → TenantContext`. The same
   middlewares run for *every* route; per-route gating happens inside
   each middleware's `dispatch` via path-prefix checks (e.g. IPAllowlist
   only checks for `/webhook/github`).
4. **Router match + dependency injection** — FastAPI resolves the route,
   then evaluates declared `Depends(...)`. The `request.app.state.ctx`
   pattern is preferred over Depends for the AppContext because it's
   set once at startup.
5. **Handler runs** — for chat: tenant transaction opens via
   `with_tenant(pool, request.state.tenant_id)`, the conversation row is
   loaded under RLS, the agent runs, and the SSE generator yields.
6. **Response streamed** — SSE keeps the TCP connection open; FastAPI
   does not close it until the generator exhausts.
7. **Middleware unwinds outside-in** in reverse — each middleware's
   post-handler code (if any) runs.

## Failure modes

- **HMAC mismatch → 403.** `HMACMiddleware` short-circuits before the
  router. Logged with route path + signature header presence; body is
  not logged.
- **Rate-limit overflow → 429.** Sliding window per IP; the resolved
  client IP is the right-most globally routable address in
  `X-Forwarded-For` (or `X-Real-IP` / `CF-Connecting-IP` /
  `Fly-Client-IP`) — see `_forwarded_global_client_ip` in middleware.
  The fallback for missing/local headers is the socket peer.
- **Missing tenant context on RLS-protected query → 0 rows.** Postgres
  RLS policies compare against `current_setting('app.current_tenant_id', true)`,
  which is `NULL` outside a `with_tenant` transaction. Queries silently
  return empty result sets. Detected by `tests/db/test_org_brain_rls_migration.py`.
- **Better Auth session missing on `/api/chats` → 401.** Frontend
  attaches a cookie-derived bearer; the chat router checks
  `_user_id(request)` early. NextAuth sets `secure: true` cookies, so
  the frontend must be HTTPS in production.
- **MCP request with shared token attempting a write → 403.**
  `authorize_write_or_raise` in [`mcp_auth.py`][mcp_auth] rejects writes
  unless the bearer resolved to a per-user identity (`kind == "user"`).

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `ALLOWED_IPS` | env | `""` | CSV custom IPs added to GitHub CIDR allowlist. |
| `API_AUTH_TOKEN` | env | `""` | Shared bearer for read-only MCP calls. |
| `GITHUB_WEBHOOK_SECRET` | env | required | HMAC secret for `/webhook/github`. |
| `LINEAR_WEBHOOK_SECRET` | env | `""` | HMAC secret for `/webhook/linear`. |

## Governing decisions

- [ADR-0004 — Better Auth + per-user tokens][adr4]
- [ADR-0005 — Postgres + RLS for multi-tenancy][adr5]

## References

- Webhook fan-out: [`webhook-fanout.md`](webhook-fanout.md)
- Tenant scoping: [`tenant-context-propagation.md`](tenant-context-propagation.md)
- Agent dispatch: [`agent-backends.md`](agent-backends.md)

[mw]: ../../src/neura/server/middleware.py
[mcp_auth]: ../../src/neura/server/mcp_auth.py
[auth_routes]: ../../src/neura/server/auth_routes.py
[api_chats]: ../../src/neura/server/api_chats.py
[chat_agent]: ../../src/neura/agents/chat_agent.py
[sse]: ../../src/neura/server/sse.py
[bootstrap]: ../../src/neura/bootstrap.py
[tenant_ctx]: ../../src/neura/db/tenant_context.py
[adr4]: ../decisions/0004-better-auth.md
[adr5]: ../decisions/0005-postgres-rls.md
