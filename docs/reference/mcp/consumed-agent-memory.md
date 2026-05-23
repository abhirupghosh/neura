---
doc_id: reference.mcp.consumed-agent-memory
title: Consumed MCP — Agent Memory (workbench)
section: reference
type: module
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
human_summary: Consumed MCP — the local hosted /mcp/agent-memory at http://127.0.0.1:7892.
  Read-only by default from the consumer side.
machine_summary: MCP config in mcp_servers/agent-memory.yaml; transport http to local
  backend; bearer API_AUTH_TOKEN; always-loaded read tools search_learnings, get_learning.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- agent-workbench
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.mcp.hosted-agent-memory
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-agent-memory.md
  html: docs/reference/mcp/consumed-agent-memory.html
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

# Consumed MCP — Agent-Memory MCP (loopback consumer)

> **Companion HTML:** [consumed-agent-memory.html](consumed-agent-memory.html)

External MCP server neura consumes. Configured in [`mcp_servers/agent-memory.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `agent-memory` |
| Transport | http |
| URL / command | `http://127.0.0.1:${BACKEND_PORT:-7892}/mcp/agent-memory` |
| Auth | `Authorization: Bearer ${API_AUTH_TOKEN}` |
| Categories | `learnings`, `documentation` |

## Always-loaded tools

- `search_learnings`
- `get_learning`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Local agents consume the hosted agent-memory MCP via loopback — same server, same auth. The hosted server is in [`reference.mcp.hosted-agent-memory`](hosted-agent-memory.md).

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/agent-memory.yaml
[transport]: ../../../src/neura/mcp/

