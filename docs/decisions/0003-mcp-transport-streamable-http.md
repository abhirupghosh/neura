---
doc_id: decisions.0003-mcp-transport-streamable-http
title: 0003. MCP Transport — Streamable HTTP via FastMCP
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
  use FastMCP's Streamable HTTP transport with stateless_http=True so any HTTP client
  (Claude Code, Codex, curl) can call MCP tools over a single POST request without
  a persistent SSE channel.
machine_summary: FastMCP servers mounted as FastAPI sub-apps via streamable_http_app().
  Each MCP instance constructed with streamable_http_path='/' and stateless_http=True
  so every JSON-RPC request is self-contained. Session manager lifecycle threaded
  into app.state.mcp_session_starters and entered by FastAPI lifespan before first
  request.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- mcp
- agent-workbench
- design-system
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0001-agent-workbench-mcp
  - decisions.0009-fastmcp-mounted-inside-fastapi
  - decisions.0004-better-auth-and-per-user-tokens
disclosure_group: decisions
source_paths:
  md: docs/decisions/0003-mcp-transport-streamable-http.md
  html: docs/decisions/0003-mcp-transport-streamable-http.html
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
  summary: Authored ADR body — Streamable HTTP + stateless_http=True transport choice
    for all three hosted MCP servers (design-system, pr-evidence, agent-memory).
  content_changed: true
  reviewers: []
  related_pr: null
order: 30
summary: Architecture decision — Neura's hosted MCP servers use FastMCP Streamable
  HTTP with stateless sessions.
---

# 0003. MCP Transport — Streamable HTTP via FastMCP

> **Companion HTML:** [0003-mcp-transport-streamable-http.html](0003-mcp-transport-streamable-http.html)

- Status: accepted
- Decision date: 2026-04 (design-system MCP landing); reaffirmed 2026-05 (agent-workbench MCPs, NEURA-540)
- Deciders: @abhirup
- Linear: [NEURA-540](https://linear.app/platform/issue/NEURA-540) (alignment fix)
- Shipped surface: `src/neura/design_system/mcp_server.py`, `src/neura/agent_workbench/evidence_mcp.py`, `src/neura/agent_workbench/memory_mcp.py`

## Context

The MCP protocol supports two transports: **stdio** (subprocess-bound, used by desktop Claude Code) and **HTTP** (network-accessible, with two sub-variants — SSE for persistent server-to-client streaming, and Streamable HTTP for request-scoped streaming over a single POST). Neura's hosted MCP servers must:

1. Serve concurrent agent clients from any network location (Claude Code, Codex CLI, curl scripts) — stdio is out.
2. Mount inside the same FastAPI process as the rest of Neura ([ADR-0009](0009-fastmcp-mounted-inside-fastapi.md)) so they share the database pool, bearer-auth middleware, and lifespan management.
3. Tolerate Railway's HTTP idle timeout (~5 min by default) and the lack of sticky sessions.
4. Be callable from agent runtimes that don't speak SSE natively (the Codex App Server's HTTP client, for one).

SSE transport with sticky sessions would require either a session affinity layer in front of Railway or an external session store. Streamable HTTP makes every JSON-RPC request self-contained, with optional streaming over the single response body for tools that emit progress events.

## Decision

All hosted MCP servers use FastMCP's **Streamable HTTP** transport with `stateless_http=True` and `json_response=True`. Each server is constructed via `FastMCP(name=…, streamable_http_path="/", stateless_http=True, json_response=True)`, and mounted as a FastAPI sub-application under `/mcp/<server-name>` via `streamable_http_app()`.

### §1 — Streamable HTTP, not SSE

`streamable_http_path="/"` makes the server expose a single endpoint (e.g., `/mcp/design-system/`) that accepts POST with JSON-RPC payloads and responds with either a single JSON response (`json_response=True`) or an event stream (when a tool yields progress events). This contrasts with the SSE variant, which would require GET `/sse` + POST `/messages` and a session ID negotiated out-of-band.

### §2 — Stateless sessions

`stateless_http=True` means FastMCP does not retain session state between requests on the server side. Every JSON-RPC request must be self-contained — the client carries any state. This unblocks horizontal scaling on Railway (no need for sticky sessions or a session store) and survives Railway's HTTP idle timeout because there is no idle connection to drop.

### §3 — Mount as FastAPI sub-app, share lifespan

Each MCP server is mounted via `app.mount("/mcp/<name>", mcp.streamable_http_app())`. The `register_*_mcp(app)` helpers append the server's session manager runner to `app.state.mcp_session_starters`; the FastAPI lifespan in [`src/neura/main.py`][main] iterates that list and enters each `mcp.session_manager.run()` async context before the first JSON-RPC request lands. This guarantees the session manager is initialized exactly once per process regardless of MCP server count.

### §4 — Permissive `allowed_hosts` for the FastMCP DNS-rebinding guard

FastMCP defaults to a strict `Host` header allowlist (`localhost`, `127.0.0.1`) which would reject every Railway request. The fix landed in NEURA-541: each MCP server constructor passes `allowed_hosts=["*"]`. The trade-off is documented in `evidence_mcp.py`: production Host validation is handled upstream by Railway's TLS termination + Neura's own CORS middleware, so the FastMCP-level guard is redundant.

### §5 — Bearer auth lives in shared middleware, not in FastMCP

Auth is enforced by the shared middleware in [`src/neura/server/mcp_auth.py`][mcp-auth] (promoted in NEURA-535 from a per-server helper). FastMCP itself sees only authenticated requests; the bearer-token verification (shared `API_AUTH_TOKEN` for reads, per-user tokens for writes) happens at the FastAPI layer above the mount point. See [ADR-0004](0004-better-auth-and-per-user-tokens.md).

## Consequences

### Positive

- Single transport, single mount pattern, single auth chain across three (and growing) hosted MCP servers.
- Stateless requests work on Railway's stock HTTP routing with no extra config.
- Any HTTP client speaking JSON-RPC over POST can call our MCP tools — no SSE library required on the client.
- Self-contained requests are trivially log-friendly: one request = one trace = one bearer = one tool call.

### Negative

- Server-pushed progress events for long-running tools require the tool itself to yield intermediate events; the transport will not chunk a synchronous return value automatically.
- The DNS-rebinding guard had to be widened to `*` — security defense-in-depth at the FastMCP layer is lost, replaced by upstream TLS + CORS.
- Two FastMCP gotchas the team has hit (both fixed in NEURA-540, NEURA-541): default `streamable_http_path` is `/mcp` (we override to `/`) and default `allowed_hosts` is `localhost-only`.

### Neutral

- Migrating to SSE later (e.g., for tools that emit hundreds of progress events per call) is a per-server choice — the mount helper signature would not change.

## Alternatives considered

1. **stdio transport.** Rejected — agents calling Neura's MCP servers are remote (not subprocess-spawned by Neura), and stdio is not network-accessible.
2. **SSE transport.** Rejected — requires sticky sessions or a session store, plus two endpoints (GET `/sse` + POST `/messages`) negotiated via session ID. Streamable HTTP gives us the same streaming capability over one endpoint without state.
3. **Standalone MCP processes (one per server).** Rejected because each MCP server depends on Neura's database pool, secrets, and bearer-auth — splitting them off would duplicate that infrastructure four times.

## Implementation outline

1. Each MCP server module exports a `register_*_mcp(app: FastAPI)` helper. The helper builds the FastMCP instance, registers tools and resources, and mounts the streamable-http sub-app.
2. The helper appends `mcp.session_manager.run` to `app.state.mcp_session_starters`. FastAPI lifespan enters each starter via `AsyncExitStack`.
3. Bearer-auth middleware runs before FastMCP sees the request; FastMCP's own auth hooks are not used.
4. Tests at `tests/agent_workbench/test_evidence_mcp.py`, `tests/agent_workbench/test_memory_mcp.py`, `tests/design_system/test_mcp_server.py` exercise the full mount via FastAPI's `TestClient`.

## Open questions

- Whether to expose an SSE variant for the design-system MCP's `seed_block_graph` tool, which can emit dozens of progress events on a large seed run. Today the tool returns one aggregate response on completion; intermediate progress would help long-running interactive seeds. Tracked as a follow-up after the first user report.

[main]: ../../src/neura/main.py
[mcp-auth]: ../../src/neura/server/mcp_auth.py
