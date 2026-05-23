---
doc_id: reference.mcp.consumed-slack
title: Consumed MCP — Slack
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
human_summary: Consumed MCP — Slack. Drives @mention handling, channel messaging,
  thread reads.
machine_summary: Slack MCP server (claude.ai-hosted in current setup); transport http
  with bearer; used by Slack flows for read/send/search across channels.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- slack-integration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.slack-oauth
  - reference.flows.slack-mention
  - reference.flows.slack-thread-reply
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-slack.md
  html: docs/reference/mcp/consumed-slack.html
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

# Consumed MCP — Slack MCP

> **Companion HTML:** [consumed-slack.html](consumed-slack.html)

External MCP server neura consumes. Configured in [`mcp_servers/slack.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `slack` |
| Transport | http |
| URL / command | (claude.ai-hosted MCP; see `.mcp.json` / settings) |
| Auth | bearer |
| Categories | `slack-integration` |

## Always-loaded tools

- `slack_send_message`
- `slack_read_channel`
- `slack_read_thread`
- `slack_search_public_and_private`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Slack read + send surface. Slack flows mostly use the native Slack client in `src/neura/slack/` for streaming `chat.update` (the MCP is geared for ad-hoc lookups by agents).

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/slack.yaml
[transport]: ../../../src/neura/mcp/

