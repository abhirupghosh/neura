---
doc_id: reference.mcp.consumed-notion
title: Consumed MCP — Notion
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
human_summary: Consumed MCP — Notion via @notionhq/notion-mcp-server (stdio). Used
  by project-construct flow and knowledge-base searches.
machine_summary: MCP config in mcp_servers/notion.yaml; transport stdio; runs `npx
  -y @notionhq/notion-mcp-server` with NOTION_TOKEN; always-loaded tools search, get_page,
  create_page, append_block_children, get_block_children.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- notion
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.project-construct
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-notion.md
  html: docs/reference/mcp/consumed-notion.html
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

# Consumed MCP — Notion MCP

> **Companion HTML:** [consumed-notion.html](consumed-notion.html)

External MCP server neura consumes. Configured in [`mcp_servers/notion.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `notion` |
| Transport | stdio |
| URL / command | (stdio: `npx -y @notionhq/notion-mcp-server`) |
| Auth | env `NOTION_TOKEN` |
| Categories | `knowledge-base` |

## Always-loaded tools

- `search`
- `get_page`
- `create_page`
- `append_block_children`
- `get_block_children`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Notion workspace reads + scaffold writes. `ProjectConstructFlow` uses this to materialize the project page tree.

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/notion.yaml
[transport]: ../../../src/neura/mcp/

