---
doc_id: reference.mcp.router
title: Reference — MCP
section: reference
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/reference/mcp/. Indexes hosted and consumed MCP
  servers.
machine_summary: Agent router for docs/reference/mcp/. Indexes hosted and consumed
  MCP servers.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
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
  md: docs/reference/mcp/CLAUDE.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: metadata_backfill
  summary: Flipped CLAUDE.md router to human_reviewed during Phase 2 of docs overhaul.
  content_changed: false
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
# Reference — MCP Servers (hosted + consumed)

> **Read when:** an agent or engineer needs to navigate or file work under `docs/reference/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [consumed-agent-memory.md](consumed-agent-memory.md) | Reference for the consumed `agent-memory` MCP server — configured in mcp_servers | draft |
| [consumed-codex.md](consumed-codex.md) | Reference for the consumed `codex` MCP server — configured in mcp_servers/codex. | draft |
| [consumed-design-system.md](consumed-design-system.md) | Reference for the consumed `design-system` MCP server — configured in mcp_server | draft |
| [consumed-github.md](consumed-github.md) | Reference for the consumed `github` MCP server — configured in mcp_servers/githu | draft |
| [consumed-greptile.md](consumed-greptile.md) | Reference for the consumed `greptile` MCP server — configured in mcp_servers/gre | draft |
| [consumed-notion.md](consumed-notion.md) | Reference for the consumed `notion` MCP server — configured in mcp_servers/notio | draft |
| [consumed-pr-evidence.md](consumed-pr-evidence.md) | Reference for the consumed `pr-evidence` MCP server — configured in mcp_servers/ | draft |
| [consumed-sentry.md](consumed-sentry.md) | Reference for the consumed `sentry` MCP server — configured in mcp_servers/sentr | draft |
| [consumed-slack.md](consumed-slack.md) | Reference for the consumed `slack` MCP server — configured in mcp_servers/slack. | draft |
| [hosted-agent-memory.md](hosted-agent-memory.md) | Reference for the hosted /mcp/agent-memory MCP server — structured learnings tie | draft |
| [hosted-design-system.md](hosted-design-system.md) | Reference for the hosted /mcp/design-system MCP server — 62 tools spanning reads | draft |
| [hosted-pr-evidence.md](hosted-pr-evidence.md) | Reference for the hosted /mcp/pr-evidence MCP server — link PR-to-ticket, upload | draft |
| [hosted-reviews.md](hosted-reviews.md) | Reference for the hosted /mcp/reviews MCP server: coding agents read neura-review results and act on findings inside Neura | draft |

## Filing rules

- `hosted-*` files document MCP servers this repo serves at `/mcp/<name>`.
- `consumed-*` files document MCP servers configured in `mcp_servers/<name>.yaml` and consumed by agents.

## Related

- [Reference root](../CLAUDE.md)
- [Architecture mcp-transport](../../architecture/mcp-transport.md)

