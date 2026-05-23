---
doc_id: reference.mcp.consumed-codex
title: Consumed MCP — Codex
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
human_summary: Consumed MCP — Codex via `codex app-server` (stdio). Used to drive
  the Codex coding agent in API-key mode.
machine_summary: MCP config in mcp_servers/codex.yaml; transport stdio; runs `codex
  app-server` with CODEX_API_KEY env; used by the Codex agent backend.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- agents
- codex
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.codex
  - api.codex-oauth
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-codex.md
  html: docs/reference/mcp/consumed-codex.html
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

# Consumed MCP — Codex MCP

> **Companion HTML:** [consumed-codex.html](consumed-codex.html)

External MCP server neura consumes. Configured in [`mcp_servers/codex.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `codex` |
| Transport | stdio |
| URL / command | (stdio: `codex app-server`) |
| Auth | env `CODEX_API_KEY` (API-key mode); per-user bridge for ChatGPT-subscription mode |
| Categories | `coding`, `code-review` |

## Always-loaded tools

- `(no always-loaded list — Codex exposes its full tool surface)`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Codex coding-agent surface. The Codex backend in src/neura/agents/codex_app_server.py manages a long-running subprocess per session.

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/codex.yaml
[transport]: ../../../src/neura/mcp/

