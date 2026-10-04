---
doc_id: architecture.overview
title: "Neura — Architecture Overview"
section: architecture
type: system
doc_kind: architecture_overview
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Top-level system overview — FastAPI app, agent backends, flows, MCP transport, db, observability."
machine_summary: "FastAPI process exposing webhook routes, REST APIs, hosted MCP mounts, and Slack Bolt; routes dispatch into event-driven flows that run LLM chat completions through the Vercel AI Gateway (GPT-6.1 Sol / GPT-6 Luna) against Postgres + Redis + Langfuse."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- agents
- flows
- mcp
- db
- observability
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0029-vercel-ai-gateway-gpt6
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0005-postgres-with-rls-for-multitenancy
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.request-lifecycle
  - architecture.agent-backends
  - architecture.flow-runner
  - architecture.mcp-transport
recommended_next_docs:
- architecture.request-lifecycle
- architecture.agent-backends
- architecture.flow-runner
disclosure_group: reference
source_paths:
  md: docs/architecture/overview.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Replaced the four-backend/OpenRouter description with the Vercel AI Gateway + GPT-6 catalog (ADR-0029).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content (component table, data flow, lifecycle, failure modes) during Phase 2 PR3 of the docs overhaul (project 012).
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
order: 1
summary: "Top-level system overview — FastAPI app, agent backends, flows, MCP transport, db, observability."
---

# Neura — Architecture Overview

Neura is a multi-source agent platform packaged as a single FastAPI process.
It receives signals from GitHub, Linear, Slack, Outlook, Teams, Figma, and
Railway; dispatches them through a flow runner whose LLM calls go through the
Vercel AI Gateway with a two-model GPT-6 catalog ([ADR-0029][adr29]); persists
state in Postgres (with RLS-scoped tenancy per [ADR-0005][adr5]); and
exposes three hosted MCP servers (design-system, pr-evidence, agent-memory)
back to remote agents.

## TL;DR

Entry point: [`src/neura/main.py`][main]. `create_app()` builds a single
FastAPI application with four middleware layers, ~20 routers, three hosted
FastMCP mounts (per [ADR-0009][adr9]), optional Slack Bolt mounting, and a
custom lifespan that runs legacy `on_event` startup/shutdown handlers
inside the same task as the MCP `AsyncExitStack` (NEURA-539 workaround).
The same process serves human REST APIs, machine MCP RPC, and webhook
ingress — there is no separate worker tier; cron-style work runs as
background tasks started in the lifespan.

## Components

| Component | Source | Purpose |
|---|---|---|
| `create_app` | [`main.py`][main] | Top-level builder. Registers middleware, routers, MCP mounts, Slack Bolt, and the custom lifespan. |
| Settings | [`config.py`][config] | Pydantic Settings; loads `.env` and rejects non-Postgres `DATABASE_URL` per [ADR-0005][adr5]. |
| AppContext | [`bootstrap.py`][bootstrap] | Wires database pool, MCP manager, repositories, Slack client, and the event router into a single object on `app.state.ctx`. |
| Middleware stack | [`server/middleware.py`][mw] | `IPAllowlistMiddleware` → `RateLimitMiddleware` → `HMACMiddleware` → `TenantContextMiddleware` (outermost first). |
| Webhook router | [`server/app.py`][webhook_router] | `POST /webhook/{github,linear,teams,outlook/calendar,outlook/mailbox}` — HMAC-verified entrypoints that normalize and fan out. |
| REST routers | [`server/api*.py`][api] | Chats, artifacts, projects, browser tests, auth, integrations, admin. |
| Chat agent + LLM gateway | [`agents/`][agents], [`llm/`][llm] | `ChatAgent` streams Vercel AI Gateway completions on GPT-6.1 Sol / GPT-6 Luna per [ADR-0029][adr29]. |
| Flow runner | [`flows/`][flows] | `FlowDefinition.matches(event) → execute(event, context)`. Event router picks one flow per normalized event. |
| MCP transport | [`mcp/transport.py`][mcp_transport] | Streamable HTTP client transport for consumed MCP servers (Linear, Greptile, Sentry, GitHub). |
| Hosted MCP mounts | [`design_system/mcp_server.py`][ds_mcp], [`agent_workbench/evidence_mcp.py`][ev_mcp], [`agent_workbench/memory_mcp.py`][mem_mcp] | Three FastMCP apps mounted into the FastAPI process per [ADR-0009][adr9]. |
| MCP auth gate | [`server/mcp_auth.py`][mcp_auth] | Shared bearer-auth ASGI middleware: shared `API_AUTH_TOKEN` for reads, per-user Better Auth tokens for writes. |
| Memory store | [`memory/store.py`][mem_store] | Unified facade over user/chat/repo memory backends (NEURA-301). |
| Tool budget | [`tools/budget.py`][tool_budget] | Per-session LRU tool-context manager with token-budget enforcement. |
| Observability | [`observability/langfuse.py`][lf] | Langfuse tracing + chat feedback emission per [ADR-0007][adr7]. |
| Database pool | [`db/connection.py`][db_pool] | asyncpg pool; placeholder rewriting; connected in lifespan startup. |
| Slack Bolt | [`server/slack.py`][slack_mount] | HTTP + optional Socket Mode (`SLACK_APP_TOKEN`); mounted at `/slack/events` when tokens present per [ADR-0015][adr15]. |

## Data flow

```
                                    ┌──────────────────────────────┐
                                    │  FastAPI process (uvicorn)   │
                                    └──────────────────────────────┘
                                                  │
   ┌────────────┐    HMAC-signed   ┌──────────────┴────────────┐
   │  GitHub    │ ───────────────► │  /webhook/github          │──┐
   │  Linear    │ ───────────────► │  /webhook/linear          │  │
   │  Slack     │ ───── Bolt ────► │  /slack/events            │  ├──► EventRouter ──► FlowDefinition
   │  Teams     │ ───────────────► │  /webhook/teams           │  │      │
   │  Outlook   │ ───────────────► │  /webhook/outlook/{cal,mb}│──┘      │
   └────────────┘                  └───────────────────────────┘         ▼
                                                                  ChatAgent
   ┌────────────┐   Bearer auth    ┌───────────────────────────┐  (Vercel AI
   │  Frontend  │ ───────────────► │  /api/chats /api/projects │   Gateway:
   │  (NextAuth)│                  │  /api/artifacts /api/me   │   GPT-6.1 Sol /
   └────────────┘                  └───────────────────────────┘   GPT-6 Luna)
                                                  │                      │
   ┌────────────┐   Bearer auth    ┌───────────────────────────┐         ▼
   │  Remote    │ ───── MCP ─────► │  /mcp/design-system       │   ┌─────────────┐
   │  agents    │ Streamable HTTP  │  /mcp/pr-evidence         │   │  Postgres   │
   │ (Claude/   │                  │  /mcp/agent-memory        │   │  + pgvector │
   │  Codex)    │                  └───────────────────────────┘   │  + RLS GUCs │
   └────────────┘                                                   └─────────────┘
                                                                          ▲
                                                         ┌────────────────┤
                                                         │  Redis (tool   │
                                                         │   LRU, queue)  │
                                                         └────────────────┘
```

## Lifecycle

Startup runs through `_lifespan` in [`main.py`][main]:

1. `dotenv.load_dotenv()` populates `os.environ` so MCP config templating
   (`${LINEAR_API_KEY}`, `${GREPTILE_API_KEY}`) resolves.
2. `Settings()` validates env; `setup_logging()` configures structlog.
3. `create_app()` registers middleware (outermost last per Starlette
   semantics), every router, the three hosted FastMCP servers, the static
   prototype-asset mount, and the default `/health` route.
4. `_lifespan` is attached via `application.router.lifespan_context` —
   *not* the constructor — so the legacy `@application.on_event("startup")`
   handlers are still walked inside the same task as the FastMCP
   `AsyncExitStack` entry (NEURA-539: FastAPI silently drops on_event handlers
   when a lifespan is passed to the constructor).
5. Startup handlers run in registration order: DB pool connect (unless
   `NEURA_SKIP_DB_LIFESPAN=1` for preview envs per NEURA-562), MCP manager
   `start_all`, workspace-token load (Linear, Slack), Phase 1 pollers (Figma,
   Railway), Slack Bolt mount (HTTP and optional Socket Mode).
6. FastMCP session managers are entered next, one per hosted MCP server,
   stashed on `app.state.mcp_session_starters` by each `register_*_mcp`
   helper.
7. Shutdown runs in reverse: stop pollers, disconnect DB pool, stop chat
   MCP servers, close DS + agent-workbench pools, shut down the GitHub
   client.

## Failure modes

- **Lifespan handler swap silently drops startup work.** Passing `lifespan=`
  to `FastAPI(...)` makes on_event handlers no-ops. Mitigated by
  `application.router.lifespan_context = _lifespan` and the explicit
  startup/shutdown handler list walk in [`main.py`][main]. Regression-tested
  in `tests/test_app_lifespan.py`.
- **Preview env DB host doesn't resolve.** Railway PR-preview envs inherit
  `DATABASE_URL` pointing at `postgres.railway.internal` but don't run
  their own Postgres service. `NEURA_SKIP_DB_LIFESPAN=1` skips pool
  connect; routes degrade via `db_pool is None` guards (NEURA-562).
- **MCP auth disabled.** A missing `API_AUTH_TOKEN` makes the hosted MCP
  servers reject every request with 401. The auth gate ([`mcp_auth.py`][mcp_auth])
  rejects writes from shared/service tokens — only per-user Better Auth
  identities may mutate (per [ADR-0004][adr4]).
- **MCP env interpolation fails.** MCP server YAML uses `${VAR}` templating;
  if `LINEAR_API_KEY` (or similar) is not in `os.environ` at startup,
  `start_all` fails. Mitigated by `load_dotenv()` running *before* MCP
  manager construction.
- **Slack tokens missing.** Without `SLACK_BOT_TOKEN` + `SLACK_SIGNING_SECRET`
  the Slack mount is skipped (logged as `slack.disabled`) — webhook routes
  still work, but `/slack/events` returns 404.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | env | required | Postgres asyncpg URL; non-Postgres schemes rejected. |
| `GITHUB_WEBHOOK_SECRET` | env | required | HMAC secret for `/webhook/github`. |
| `LINEAR_WEBHOOK_SECRET` | env | `""` | HMAC secret for `/webhook/linear`. |
| `SLACK_BOT_TOKEN` / `SLACK_SIGNING_SECRET` | env | `""` | Gate Slack mount. |
| `SLACK_APP_TOKEN` | env | `""` | Enables Slack Socket Mode (vs HTTP-only). |
| `API_AUTH_TOKEN` | env | `""` | Shared bearer accepted by every hosted MCP server for reads. |
| `AI_GATEWAY_API_KEY` | env | `""` | Vercel AI Gateway — every LLM call per [ADR-0029][adr29]. |
| `LANGFUSE_*` | env | optional | Tracing per [ADR-0007][adr7]. |
| `NEURA_SKIP_DB_LIFESPAN` | env | `0` | Skip DB pool connect for Railway preview envs. |
| `WORK_DIR` | env | platform tmp | Per-flow scratch directory. |

## Governing decisions

- [ADR-0002 — Agent backend choice][adr2] (superseded by ADR-0029)
- [ADR-0029 — Vercel AI Gateway and the GPT-6 model catalog][adr29]
- [ADR-0003 — MCP transport (Streamable HTTP via FastMCP)][adr3]
- [ADR-0004 — Better Auth + per-user tokens][adr4]
- [ADR-0005 — Postgres + RLS for multi-tenancy][adr5]
- [ADR-0007 — Langfuse observability][adr7]
- [ADR-0009 — FastMCP mounts inside FastAPI][adr9]

## References

- Request lifecycle: [`architecture/request-lifecycle.md`](request-lifecycle.md)
- Deployment topology: [`architecture/deployment.md`](deployment.md)
- Repo CLAUDE.md: [`../../CLAUDE.md`](../../CLAUDE.md)

[main]: ../../src/neura/main.py
[config]: ../../src/neura/config.py
[bootstrap]: ../../src/neura/bootstrap.py
[mw]: ../../src/neura/server/middleware.py
[webhook_router]: ../../src/neura/server/app.py
[api]: ../../src/neura/server/
[agents]: ../../src/neura/agents/
[flows]: ../../src/neura/flows/
[mcp_transport]: ../../src/neura/mcp/transport.py
[ds_mcp]: ../../src/neura/design_system/mcp_server.py
[ev_mcp]: ../../src/neura/agent_workbench/evidence_mcp.py
[mem_mcp]: ../../src/neura/agent_workbench/memory_mcp.py
[mcp_auth]: ../../src/neura/server/mcp_auth.py
[mem_store]: ../../src/neura/memory/store.py
[tool_budget]: ../../src/neura/tools/budget.py
[lf]: ../../src/neura/observability/langfuse.py
[db_pool]: ../../src/neura/db/connection.py
[slack_mount]: ../../src/neura/server/slack.py
[adr2]: ../decisions/0002-agent-backend-choice.md
[adr29]: ../decisions/0029-vercel-ai-gateway-gpt6.md
[llm]: ../../src/neura/llm/
[adr3]: ../decisions/0003-mcp-transport.md
[adr4]: ../decisions/0004-better-auth.md
[adr5]: ../decisions/0005-postgres-rls.md
[adr7]: ../decisions/0007-langfuse-observability.md
[adr9]: ../decisions/0009-fastmcp-mounts.md
[adr15]: ../decisions/0015-slack-socket-mode.md
