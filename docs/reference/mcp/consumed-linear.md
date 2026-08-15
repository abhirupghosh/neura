---
doc_id: reference.mcp.consumed-linear
title: Consumed MCP — Linear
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
human_summary: Consumed MCP — Linear at https://mcp.linear.app/mcp. Used by agents
  for issue tracking, status transitions, comments.
machine_summary: MCP config in mcp_servers/linear.yaml; transport http; bearer LINEAR_API_KEY;
  always-loaded tools list_issues, get_issue, save_issue, list_issue_statuses.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- linear-integration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.linear
  - api.webhook-linear
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-linear.md
  html: docs/reference/mcp/consumed-linear.html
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

# Consumed MCP — Linear MCP

> **Companion HTML:** [consumed-linear.html](consumed-linear.html)

External MCP server neura consumes. Configured in [`mcp_servers/linear.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `linear` |
| Transport | http |
| URL / command | https://mcp.linear.app/mcp |
| Auth | `Authorization: Bearer ${LINEAR_API_KEY}` |
| Categories | `issue-tracking` |

## Always-loaded tools

- `list_issues`
- `get_issue`
- `save_issue`
- `list_issue_statuses`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Legacy consumed Linear MCP. Agent ticket-of-record is now GitHub Issues
(`owner/repo#number`) via `gh` and `/mcp/agent-workbench`. `/implement`,
`/update-ticket`, and the issue-manager subagent no longer write Linear.
Keep this server only if a leftover human Linear workflow still needs it.

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/linear.yaml
[transport]: ../../../src/neura/mcp/

