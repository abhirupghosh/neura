---
doc_id: reference.mcp.consumed-pr-evidence
title: Consumed MCP — PR Evidence (workbench)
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
human_summary: Consumed MCP — the local hosted /mcp/pr-evidence at http://127.0.0.1:7892.
  Read-only by default from the consumer side.
machine_summary: MCP config in mcp_servers/pr-evidence.yaml; transport http to local
  backend; bearer API_AUTH_TOKEN; always-loaded read tools get_pr_context, list_evidence,
  get_evidence.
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
  - reference.mcp.hosted-pr-evidence
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-pr-evidence.md
  html: docs/reference/mcp/consumed-pr-evidence.html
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

# Consumed MCP — PR Evidence MCP (loopback consumer)

> **Companion HTML:** [consumed-pr-evidence.html](consumed-pr-evidence.html)

External MCP server neura consumes. Configured in [`mcp_servers/pr-evidence.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `pr-evidence` |
| Transport | http |
| URL / command | `http://127.0.0.1:${BACKEND_PORT:-7892}/mcp/pr-evidence` |
| Auth | `Authorization: Bearer ${API_AUTH_TOKEN}` |
| Categories | `evidence`, `documentation` |

## Always-loaded tools

- `get_pr_context`
- `list_evidence`
- `get_evidence`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Local agents consume the hosted PR-evidence MCP via loopback — same server, same auth, just from the agent side. The hosted server is in [`reference.mcp.hosted-pr-evidence`](hosted-pr-evidence.md).

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/pr-evidence.yaml
[transport]: ../../../src/neura/mcp/

