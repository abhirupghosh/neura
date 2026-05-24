---
doc_id: reference.mcp.consumed-sentry
title: Consumed MCP — Sentry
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
human_summary: Consumed MCP — Sentry at https://mcp.sentry.dev/mcp. Used by agents
  to inspect issues, events, releases.
machine_summary: MCP config in mcp_servers/sentry.yaml; transport http; bearer SENTRY_AUTH_TOKEN
  with SENTRY_ORG env; always-loaded tools search_issues, get_issue_details.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- observability
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-sentry.md
  html: docs/reference/mcp/consumed-sentry.html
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

# Consumed MCP — Sentry MCP

> **Companion HTML:** [consumed-sentry.html](consumed-sentry.html)

External MCP server neura consumes. Configured in [`mcp_servers/sentry.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `sentry` |
| Transport | http |
| URL / command | https://mcp.sentry.dev/mcp |
| Auth | `Authorization: Bearer ${SENTRY_AUTH_TOKEN}`, env `SENTRY_ORG` |
| Categories | `monitoring` |

## Always-loaded tools

- `search_issues`
- `get_issue_details`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Issue triage. Agents fetching Sentry issues + events to debug failures.

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/sentry.yaml
[transport]: ../../../src/neura/mcp/

