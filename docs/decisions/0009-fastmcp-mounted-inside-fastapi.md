---
doc_id: decisions.0009-fastmcp-mounted-inside-fastapi
title: 0009. FastMCP Mounts Inside FastAPI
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
human_summary: Neura's hosted MCP servers (design-system, pr-evidence, agent-memory)
  run inside the same FastAPI process as the rest of the app — mounted as ASGI sub-apps
  via app.mount, sharing the asyncpg pool, bearer-auth middleware, structlog config,
  and lifespan management. No separate processes, no separate deployments.
machine_summary: Each MCP server exposes a register_*_mcp(app) helper called from
  create_app() in main.py. Helper builds the FastMCP instance, registers tools/resources,
  mounts via app.mount('/mcp/<name>', mcp.streamable_http_app()), and appends mcp.session_manager.run
  to app.state.mcp_session_starters which the lifespan iterates via AsyncExitStack
  before first request.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- mcp
- fastapi
- agent-workbench
- design-system
related_docs:
  implements: []
  depends_on:
  - decisions.0003-mcp-transport-streamable-http
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0001-agent-workbench-mcp
  - decisions.0004-better-auth-and-per-user-tokens
disclosure_group: decisions
source_paths:
  md: docs/decisions/0009-fastmcp-mounted-inside-fastapi.md
  html: docs/decisions/0009-fastmcp-mounted-inside-fastapi.html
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
  summary: Authored ADR body — FastMCP servers mounted as ASGI sub-apps inside Neura's
    main FastAPI process; shared lifespan, pool, auth.
  content_changed: true
  reviewers: []
  related_pr: null
order: 90
summary: Architecture decision — FastMCP servers run inside the same FastAPI process
  as Neura, sharing pool/auth/lifespan.
---

# 0009. FastMCP Mounts Inside FastAPI

> **Companion HTML:** [0009-fastmcp-mounted-inside-fastapi.html](0009-fastmcp-mounted-inside-fastapi.html)

- Status: accepted
- Decision date: 2026-Q2 (design-system MCP landing; reaffirmed by agent-workbench MCPs)
- Deciders: @abhirup
- Linear: [NEURA-535](https://linear.app/platform/issue/NEURA-535), [NEURA-540](https://linear.app/platform/issue/NEURA-540)
- Shipped surface: `src/neura/main.py` (lifespan + mount calls), `src/neura/design_system/mcp_server.py`, `src/neura/agent_workbench/{evidence_mcp,memory_mcp}.py`

## Context

[ADR-0003](0003-mcp-transport-streamable-http.md) settles the transport (Streamable HTTP); this ADR settles the *deployment* shape. There are two viable patterns:

1. **Standalone MCP processes.** One Python process per MCP server. Each has its own connection pool, its own auth chain, its own deploy target on Railway.
2. **In-process mounts.** FastMCP servers mounted as ASGI sub-apps inside Neura's main FastAPI process. Shared event loop, shared pool, shared middleware stack.

Constraints:

- Each MCP server depends on Neura's asyncpg pool, the bearer-auth middleware, structlog config, and Infisical-resolved secrets. Duplicating that infrastructure per process is real cost — three pools, three middleware stacks, three deploys.
- All three MCP servers serve agent workloads with bursty traffic patterns; one process with a shared pool absorbs bursts better than three small pools each.
- Operationally, "one Neura service on Railway" is simpler than "one Neura + three MCP services on Railway." Logs colocated, metrics colocated, deploys atomic.

The decision moment was the design-system MCP landing — the first hosted MCP server. The pattern set there had to work for agent-workbench's two MCPs four months later without rework. It did.

## Decision

All hosted FastMCP servers are mounted as ASGI sub-applications inside Neura's main FastAPI process. They share the database pool, bearer-auth middleware, structlog config, Infisical secrets resolution, and the lifespan lifecycle. No separate processes, no separate deploys.

### §1 — One FastAPI process, multiple FastMCP mounts

[`src/neura/main.py`][main] is the single entry point. Inside `create_app()`:

```python
application = FastAPI(...)
register_design_system_mcp(application)   # mounts /mcp/design-system
register_pr_evidence_mcp(application)     # mounts /mcp/pr-evidence
register_agent_memory_mcp(application)    # mounts /mcp/agent-memory
```

Each `register_*_mcp(app)` helper is the seam: it builds the FastMCP instance, registers tools and resources, and calls `app.mount("/mcp/<name>", mcp.streamable_http_app())`. The helper returns the FastMCP instance for testing; production code ignores the return value.

### §2 — Session manager lifecycle threaded through `app.state`

FastMCP needs an async context entered before the first JSON-RPC request lands. Each register helper appends `mcp.session_manager.run` to `app.state.mcp_session_starters` (a list of async-context-manager callables). The FastAPI lifespan in `main.py` enters each starter via `contextlib.AsyncExitStack`:

```python
async with contextlib.AsyncExitStack() as stack:
    for starter in app.state.mcp_session_starters:
        await stack.enter_async_context(starter())
    yield  # FastAPI request loop runs here
# All MCP session managers exit cleanly on shutdown
```

Adding a fourth MCP server is one append; the lifespan handles it. This pattern avoids race conditions (lifespan completes before the first request) and avoids leaks (AsyncExitStack guarantees teardown on shutdown).

### §3 — Shared infrastructure across mounts

Mounted MCP servers transparently inherit:

- **Database pool.** All three MCP servers fetch the asyncpg pool via `get_pool()` from `neura.agent_workbench.pool` (which delegates to a Neura-wide accessor). Connection lifetime is one pool, shared.
- **Bearer-auth middleware.** [`src/neura/server/mcp_auth.py`][mcp-auth] runs as a FastAPI middleware *outside* the MCP mounts. It rejects unauthenticated requests before they reach FastMCP. See [ADR-0004](0004-better-auth-and-per-user-tokens.md).
- **structlog.** All three MCP servers use the same structlog config; log lines from a tool call are visually indistinguishable from log lines from a regular API route.
- **CORS, error handlers, exception middleware.** Inherited from the parent FastAPI app.

### §4 — Mount paths and setup routes

The mount paths are stable: `/mcp/design-system`, `/mcp/pr-evidence`, `/mcp/agent-memory`. Each MCP also exposes a public setup-doc route at `/mcp/<name>/setup` (and `/.well-known/mcp/<name>`) that returns the markdown client setup guide — these are regular FastAPI routes outside the FastMCP mount, registered by the same helper.

### §5 — Health and readiness contributions

Each MCP server contributes to the app-wide health/ready endpoints. `register_*_mcp` registers a health hook (DB pool check + R2 reachability check for the evidence MCP). The shared `/healthz` and `/readyz` aggregate all hooks. A degraded MCP marks the whole app degraded — which is correct, because clients are calling `https://api.neura.abhirupghosh.com` and we want one health truth.

## Consequences

### Positive

- One pool, one process, one deploy — operational surface area scales sub-linearly with MCP server count.
- Cross-MCP transactions are cheap (same connection pool, same event loop). The `seed_block_graph` design-system tool can commit DB writes in the same pool as `record_learning` from agent-memory if a feature ever spans them.
- Shared bearer-auth means changes to auth (token rotation, role gates) land once for all MCP servers.
- Log lines from tool calls land in the same stream as API request lines; debugging mixed flows (HTTP → MCP → HTTP) is one log scan, not three.

### Negative

- A bug in one MCP server (memory leak, blocked event loop) takes down the whole Neura process. Mitigated by FastMCP's stateless handlers and structlog crash visibility; not yet by process-level isolation.
- Restarting one MCP server requires restarting the whole app. We don't have hot-reload for MCP mounts.
- Scaling decisions are coupled — the design-system MCP can't be scaled independently from PR-evidence. At v1 traffic this doesn't matter; at 10x it might.
- The lifespan starter pattern is a Neura-specific convention. Anyone reading the code expecting standard FastMCP examples (which assume top-level main()) has to translate.

### Neutral

- If we later split one MCP server off to its own process (e.g., the design-system MCP grows hot), the `register_*_mcp` helper signature already isolates the seam: the helper would change from `app.mount(...)` to "no-op; this MCP is now a separate service."

## Alternatives considered

1. **Standalone process per MCP server.** Rejected for the cost reasons in Context. Three pools, three deploys, three log streams for the v1 traffic level. Will reconsider when we have a measured bottleneck or a multi-team ownership story that wants process isolation.
2. **MCP servers as background asyncio tasks (not ASGI mounts).** Rejected — FastMCP's `streamable_http_app()` is built for ASGI mounting; bypassing it would re-implement transport.
3. **One unified MCP server with namespaced tools.** Considered briefly. Rejected because the three MCPs have different write-auth policies, different storage backends (Postgres-only vs Postgres+R2), and different operational concerns. The namespace separation is also the boundary on which we'd later split processes.

## Implementation outline

1. Each MCP server module exports `register_<name>_mcp(app: FastAPI) -> FastMCP`.
2. The helper constructs the FastMCP instance per [ADR-0003](0003-mcp-transport-streamable-http.md) (Streamable HTTP, stateless), registers tools, mounts at `/mcp/<name>`, registers setup routes, and appends session manager runner to `app.state.mcp_session_starters`.
3. `main.py`'s `create_app()` calls each `register_*_mcp` in order. The lifespan AsyncExitStack-enters every starter before yielding.
4. `app.state.mcp_session_starters` is initialized to `[]` at app construction time so the lifespan is safe even if no MCP server is registered (e.g., for testing).
5. Tests at `tests/test_main_lifespan.py`, `tests/agent_workbench/test_evidence_mcp.py`, `tests/design_system/test_mcp_server.py` exercise the full mount via `TestClient`.

## Open questions

- Whether to expose per-MCP request counters / latency histograms separately in the Langfuse traces or in a Prometheus endpoint. Today MCP tool calls show up as Langfuse spans nested under the calling agent's trace; cross-MCP latency comparison is harder than it should be.
- Process isolation for the design-system MCP if it grows into a long-running write path (e.g., the shotgun image-generation tool). Tracked as a follow-up; no measured bottleneck yet.

[main]: ../../src/neura/main.py
[mcp-auth]: ../../src/neura/server/mcp_auth.py
