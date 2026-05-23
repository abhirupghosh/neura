---
doc_id: reference.mcp.consumed-github
title: Consumed MCP — GitHub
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
human_summary: Consumed MCP — GitHub via @modelcontextprotocol/server-github (stdio).
  Used by agents for repo + PR operations.
machine_summary: MCP config in mcp_servers/github.yaml; transport stdio; runs `npx
  -y @modelcontextprotocol/server-github` with GITHUB_TOKEN env; always-loaded tools
  search_repositories, get_file_contents, create_pull_request.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- github-integration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.webhook-github
  - api.github-app
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/consumed-github.md
  html: docs/reference/mcp/consumed-github.html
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

# Consumed MCP — GitHub MCP

> **Companion HTML:** [consumed-github.html](consumed-github.html)

External MCP server neura consumes. Configured in [`mcp_servers/github.yaml`][cfg].

## Endpoint

| Field | Value |
|---|---|
| Name | `github` |
| Transport | stdio |
| URL / command | (stdio: `npx -y @modelcontextprotocol/server-github`) |
| Auth | env `GITHUB_TOKEN` |
| Categories | `git`, `code-analysis` |

## Always-loaded tools

- `search_repositories`
- `get_file_contents`
- `create_pull_request`

Additional tools become available on demand (load via the MCP client when needed).

## Purpose

Standard GitHub API operations exposed as MCP tools (search, file reads, PR open). Used when the hosted GitHub App auth isn't required (e.g. read-only operations across orgs).

## Health + transport

The MCP transport + health-check layer lives in [`src/neura/mcp/`][transport]. A
failed health check causes the registry to skip the server for new sessions.

## Failure modes

- Auth missing or expired — registry marks server unavailable; agents fall back to no-MCP mode for that category.
- Transport failure (stdio crash / http 5xx) — tool calls raise; agent retries one level up.
- Upstream rate-limit — same as transport failure; consider per-tenant backoff.

[cfg]: ../../../mcp_servers/github.yaml
[transport]: ../../../src/neura/mcp/

