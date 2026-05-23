---
doc_id: encyclopedia.mcp
title: "MCP — Glossary"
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
human_summary: "Glossary for MCP — server, transport, FastMCP mount, hosted vs consumed, tool, resource, prompt, setup URL."
machine_summary: "Defines MCP server, MCPTransport, FastMCP mount, hosted MCP servers (design-system, pr-evidence, agent-memory), consumed servers (Linear, Greptile, Sentry, GitHub), tools, resources, prompts, setup URLs."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.mcp-transport
  - encyclopedia.tools-and-skills
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/mcp.md
  html: docs/encyclopedia/mcp.html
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

# MCP — Glossary

> **Companion HTML:** [mcp.html](mcp.html)

Glossary for the Model Context Protocol layer. Code lives in
[`src/neura/mcp/`][mcp] (client side) and the FastMCP mount helpers in
[`src/neura/design_system/mcp_server.py`][ds_mcp],
[`src/neura/agent_workbench/evidence_mcp.py`][ev_mcp], and
[`src/neura/agent_workbench/memory_mcp.py`][mem_mcp] (host side).
Architecture: [`mcp-transport.md`](../architecture/mcp-transport.md).

## MCP server

A process (or in-process FastAPI mount) that exposes tools, resources,
and prompts via the Model Context Protocol JSON-RPC vocabulary.

## MCP transport

The wire protocol that carries JSON-RPC frames between an MCP client
and an MCP server. Neura's `MCPTransport` ABC in
[`mcp/transport.py`][transport] has two concrete implementations:
`StdioTransport` (subprocess stdin/stdout) and HTTP (Streamable HTTP).

## FastMCP mount

Per [ADR-0009][adr9], hosted MCP servers mount inside the FastAPI
process at a path like `/mcp/design-system`. Each mount registers an
ASGI lifespan starter onto `app.state.mcp_session_starters` so the
session manager is entered in the lifespan `AsyncExitStack`.

## Hosted MCP server

A FastMCP server Neura runs and serves to remote agents. Three ship:
**design-system** (62 tools, design DB read+write),
**pr-evidence** (7 tools, R2 evidence + PR↔Linear linkage),
**agent-memory** (6 tools, structured learnings per PR). Setup URLs:

- https://api.neura.abhirupghosh.com/mcp/design-system/setup
- https://api.neura.abhirupghosh.com/mcp/pr-evidence/setup
- https://api.neura.abhirupghosh.com/mcp/agent-memory/setup

## Consumed MCP server

A remote (or local stdio) MCP server Neura calls as a *client* via
`MCPClientManager`. Configured in `mcp_servers/*.yaml`. Production set:
Linear, Greptile, Sentry, GitHub.

## Tool

A JSON-RPC method exposed via the `tools/list` + `tools/call` MCP
vocabulary. Neura's `ToolDefinition` ([`agents/schema.py`][tool_def])
wraps both built-in and MCP-discovered tools in one shape.

## Resource

A read-only document or data fetched via `resources/read`. The
design-system MCP server exposes three: `design-system://schema-doc`,
`design-system://agent-guide`, `design-system://field-docs`.

## Prompt

A pre-defined prompt template fetched via `prompts/get`. Sparse in
Neura today; agents typically build prompts from agent definitions and
the prompt assembler instead.

## MCP setup URL

A documented endpoint that returns a Claude Desktop / Codex CLI install
snippet for a hosted MCP server. Convention: `<server-path>/setup`.

## Streamable HTTP

The MCP transport used for hosted servers per [ADR-0003][adr3]. Unlike
plain HTTP, it preserves a persistent stream so server-initiated
notifications work.

## Failure modes

- **Workspace token missing for a consumed server.** Linear /
  Greptile / Sentry return 401 until `LINEAR_API_KEY` (etc.) is set in
  env or DB workspace overrides.
- **Stale tool cache.** 5-minute Redis TTL on tool discovery; newly
  added tools take up to 5min to surface to chat.
- **FastMCP session manager not entered.** Mounting without pushing the
  starter onto `mcp_session_starters` causes 500s on every request.
- **Shared token on write.** Rejected by `authorize_write_or_raise`.

## References

- Architecture: [`../architecture/mcp-transport.md`](../architecture/mcp-transport.md)
- Setup guide: [`../../src/neura/design_system/docs/MCP_CLIENT_SETUP.md`](../../src/neura/design_system/docs/MCP_CLIENT_SETUP.md)
- Setup guide: [`../../src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md`](../../src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md)
- ADR-0003: [`../decisions/0003-mcp-transport.md`](../decisions/0003-mcp-transport.md)
- ADR-0009: [`../decisions/0009-fastmcp-mounts.md`](../decisions/0009-fastmcp-mounts.md)

[mcp]: ../../src/neura/mcp/
[transport]: ../../src/neura/mcp/transport.py
[tool_def]: ../../src/neura/agents/schema.py
[ds_mcp]: ../../src/neura/design_system/mcp_server.py
[ev_mcp]: ../../src/neura/agent_workbench/evidence_mcp.py
[mem_mcp]: ../../src/neura/agent_workbench/memory_mcp.py
[adr3]: ../decisions/0003-mcp-transport.md
[adr9]: ../decisions/0009-fastmcp-mounts.md
