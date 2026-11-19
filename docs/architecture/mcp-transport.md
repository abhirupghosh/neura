---
doc_id: architecture.mcp-transport
title: "MCP Transport"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-18'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of MCP transports — stdio for consumed servers, Streamable HTTP via FastMCP for hosted servers, bearer-auth gate, per-user vs shared tokens."
machine_summary: "MCPTransport ABC with StdioTransport (consumed) + HTTP (Streamable HTTP) transports. Three hosted MCP mounts via FastMCP: /mcp/design-system, /mcp/pr-evidence, /mcp/agent-memory. BearerAuthASGIMiddleware classifies tokens as shared (API_AUTH_TOKEN) or user (Better Auth); writes require user kind."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- mcp
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  - architecture.security
  governed_by:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
  - decisions.0004-better-auth-and-per-user-tokens
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.agent-backends
  - encyclopedia.mcp
recommended_next_docs:
- encyclopedia.mcp
- architecture.security
- architecture.agent-backends
disclosure_group: reference
source_paths:
  md: docs/architecture/mcp-transport.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: updated
  summary: Listed the /mcp/reviews review MCP in the components table.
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
order: 5
summary: "Architecture of Streamable HTTP MCP — FastMCP mounted in FastAPI, auth gate, sessions, per-user tokens."
---

# MCP Transport

Neura is both an MCP **client** (consuming Linear, Greptile, Sentry,
GitHub MCP servers for chat tool-calls) and an MCP **host** (serving
design-system, pr-evidence, and agent-memory to remote agents). Per
[ADR-0003][adr3], the host transport is Streamable HTTP via FastMCP; per
[ADR-0009][adr9], those servers mount inside the same FastAPI process.
Auth is bearer-token based, classified per [ADR-0004][adr4] into shared
(read-only) and per-user (read+write) identities by the gate in
[`server/mcp_auth.py`][mcp_auth].

## Components

| Component | Source | Purpose |
|---|---|---|
| `MCPTransport` ABC | [`mcp/transport.py`][transport] | `start` / `stop` / `send_request` / `is_alive`. |
| `StdioTransport` | [`mcp/transport.py`][transport] | Subprocess stdin/stdout JSON-RPC. Used for locally-installed MCP servers. |
| `HTTPTransport` | [`mcp/transport.py`][transport] | Streamable HTTP client; talks to remote MCP servers (Linear, Greptile, hosted Neura mounts). |
| `MCPClientManager` | [`mcp/client_manager.py`][client_manager] | Pool of transports keyed by server name; `start_all(configs)` / `stop_all`. |
| `MCPServerRegistry` | [`mcp/registry.py`][registry] | Tool discovery + 5-min Redis tool cache (`mcp_tools_key`). |
| `ToolsetSelector` | [`mcp/toolset_selector.py`][selector] | Filters available MCP servers by project integrations (Linear, GitHub, Notion). |
| `server_config.set_mcp_env_overrides` | [`mcp/server_config.py`][server_config] | Runtime env overrides for `${VAR}` interpolation in YAML configs (used to inject workspace tokens). |
| `register_design_system_mcp` | [`design_system/mcp_server.py`][ds_mcp] | Builds FastMCP app + 62 tools + 3 resources; mounts at `/mcp/design-system`. |
| `register_pr_evidence_mcp` | [`agent_workbench/evidence_mcp.py`][ev_mcp] | 7 tools; mounts at `/mcp/pr-evidence`. |
| `register_agent_memory_mcp` | [`agent_workbench/memory_mcp.py`][mem_mcp] | 6 tools; mounts at `/mcp/agent-memory`. |
| `register_reviews_mcp` | [`reviews_mcp/server.py`][reviews_mcp] | 8 tools for coding agents (review reads, Neura-side finding actions, feedback); personal tokens only via `ReviewsAuthASGIMiddleware`; mounts at `/mcp/reviews`. See [hosted-reviews](../reference/mcp/hosted-reviews.md). |
| `BearerAuthASGIMiddleware` | [`server/mcp_auth.py`][mcp_auth] | Classifies bearer as `shared` (API_AUTH_TOKEN) or `user` (Better Auth); stashes ctx on scope. |
| `authorize_write_or_raise` | [`server/mcp_auth.py`][mcp_auth] | Per-tool gate that rejects writes from non-user identities per [ADR-0004][adr4]. |
| `instrumented` decorator | [`server/mcp_auth.py`][mcp_auth] | Structured per-tool log line (duration, success, error category, correlation id, client id). |

## Data flow

```
        ┌──────────────────────── consumed MCP ────────────────────────┐
        │                                                              │
ChatAgent / FlowDefinition                                              │
   │ tool call                                                          │
   ▼                                                                    │
MCPClientManager.send_request(server, method, params)                  │
   │                                                                    │
   ▼                                                                    │
StdioTransport (subprocess)  ──or──  HTTPTransport (Streamable HTTP)   │
   │                                            │                       │
   ▼                                            ▼                       │
linear-mcp / greptile-mcp /                Remote FastMCP               │
sentry-mcp / github-mcp                    (incl. peer Neura)           │
                                                                        │
        ┌──────────────────────── hosted MCP ──────────────────────────┐
        │                                                              │
External Claude/Codex agent                                             │
   │ POST /mcp/design-system (Streamable HTTP, bearer)                  │
   ▼                                                                    │
BearerAuthASGIMiddleware                                                │
   │ classify_bearer(req) → {kind: shared|user, client_id, user_id?}    │
   │ stash on ASGI scope                                                │
   ▼                                                                    │
FastMCP app (design-system / pr-evidence / agent-memory)                │
   │ tool dispatch (62 / 7 / 6 tools)                                   │
   │   ├─ instrumented(...) → structlog event                           │
   │   └─ authorize_write_or_raise(scope) on write tools                │
   ▼                                                                    │
asyncpg pool (design-system DB or agent_workbench schema)               │
```

## Lifecycle

### Consumed servers

1. **Bootstrap** — `bootstrap.create_app_context` builds `MCPClientManager`
   and the YAML configs from `mcp_servers/`.
2. **Startup** — `mcp_manager.start_all(configs)` spawns each transport.
   `set_mcp_env_overrides` populates `${LINEAR_API_KEY}` etc. from DB
   workspace tokens (Linear) or env (others).
3. **Tool discovery** — On first `discover_all_tools`, the registry walks
   each server's `tools/list` JSON-RPC; results cache to Redis for 5min.
4. **Use** — Chat and flows call `manager.send_request(server, "tools/call",
   {name, arguments})`.
5. **Shutdown** — `mcp_manager.stop_all` terminates subprocesses /
   closes HTTP clients.

### Hosted servers

1. **Mount** — `register_*_mcp(app)` builds the FastMCP app, wraps it in
   `BearerAuthASGIMiddleware`, and pushes a session-manager starter onto
   `app.state.mcp_session_starters` for the lifespan to enter.
2. **Auth** — Every request hits the middleware first. `Authorization:
   Bearer <token>` is classified:
   - `token == API_AUTH_TOKEN` → `kind="shared"`, `client_id="tok:<sha12>"`.
   - Otherwise resolve via Better Auth → `kind="user"`,
     `client_id="user:<uuid>"`, plus `user_id` and `email`.
   - Anything else → 401.
3. **Tool dispatch** — FastMCP routes to the registered tool function.
   Write tools call `authorize_write_or_raise(scope)` early; reads do not.
4. **Logging** — `instrumented(log_event="design_system_mcp.tool")` emits
   one JSON line per call with duration, success, error category/code,
   correlation id, and `client_id`. Unexpected exceptions become
   `server:internal_error`.

## Failure modes

- **Shared token attempting a write → 403.**
  `authorize_write_or_raise` raises `MCPToolError("auth:write_denied")`
  before the SQL fires. Test surface: `tests/test_mcp_auth.py`.
- **Workspace token missing for consumed server → 401 from upstream.**
  E.g. `LINEAR_API_KEY` empty → Linear MCP refuses. Mitigated by
  `_load_workspace_tokens` startup hook in `main.py` that reads DB
  workspace API keys and calls `set_mcp_env_overrides`.
- **Stale tool cache after server change.** 5-minute Redis TTL means
  newly-added tools take up to 5min to surface. Mitigation: explicit
  `refresh_views`-style call after seeding, or pass through Redis bust.
- **FastMCP session manager not entered.** Returning the FastMCP app
  alone is insufficient — its session manager must be entered via the
  lifespan `AsyncExitStack`. Forgetting causes 500s on every request.
  `main.py` walks `app.state.mcp_session_starters` to avoid this.
- **`load_dotenv` not called before MCP start.** `${VAR}` interpolation
  reads `os.environ`; if `dotenv.load_dotenv()` hasn't run, secrets are
  empty strings. Mitigation: `dotenv.load_dotenv()` at module top of
  `main.py`, before `create_app`.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `API_AUTH_TOKEN` | env | `""` | Shared bearer for read-only MCP requests. |
| `LINEAR_API_KEY` | env or workspace DB | `""` | Linear MCP bearer (workspace-level). |
| `GREPTILE_API_KEY` | env | `""` | Greptile MCP bearer. |
| `SENTRY_AUTH_TOKEN` | env | `""` | Sentry MCP bearer. |
| `mcp_servers/*.yaml` | repo | n/a | Per-server transport + command + env template. |

## Governing decisions

- [ADR-0003 — MCP transport (Streamable HTTP via FastMCP)][adr3]
- [ADR-0004 — Better Auth + per-user tokens][adr4]
- [ADR-0009 — FastMCP mounts inside FastAPI][adr9]

## References

- Encyclopedia: [`../encyclopedia/mcp.md`](../encyclopedia/mcp.md)
- Setup guide: [`../../src/neura/design_system/docs/MCP_CLIENT_SETUP.md`](../../src/neura/design_system/docs/MCP_CLIENT_SETUP.md)
- Setup guide: [`../../src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md`](../../src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md)

[transport]: ../../src/neura/mcp/transport.py
[client_manager]: ../../src/neura/mcp/client_manager.py
[registry]: ../../src/neura/mcp/registry.py
[selector]: ../../src/neura/mcp/toolset_selector.py
[server_config]: ../../src/neura/mcp/server_config.py
[ds_mcp]: ../../src/neura/design_system/mcp_server.py
[ev_mcp]: ../../src/neura/agent_workbench/evidence_mcp.py
[mem_mcp]: ../../src/neura/agent_workbench/memory_mcp.py
[reviews_mcp]: ../../src/neura/reviews_mcp/server.py
[mcp_auth]: ../../src/neura/server/mcp_auth.py
[adr3]: ../decisions/0003-mcp-transport.md
[adr4]: ../decisions/0004-better-auth.md
[adr9]: ../decisions/0009-fastmcp-mounts.md
