---
doc_id: reference.mcp.hosted-agent-memory
title: Hosted MCP — Agent Memory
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
human_summary: Hosted MCP at /mcp/agent-memory — 6 tools for recording and searching
  structured agent learnings keyed by (repo, pr_number, agent_id).
machine_summary: FastMCP server mounted at /mcp/agent-memory (Streamable HTTP); 6
  tools (record, search, list_for_pr, get, delete, tag); Postgres tsvector full-text
  search; per-user bearer for writes.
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
  governed_by:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.mcp.hosted-pr-evidence
  - api.me
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/hosted-agent-memory.md
  html: docs/reference/mcp/hosted-agent-memory.html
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

# Hosted MCP — Agent Memory

> **Deleted.** Production no longer serves `/mcp/agent-memory`. Point
> clients at [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup).
> This page is historical.

> **Companion HTML:** [hosted-agent-memory.html](hosted-agent-memory.html)

FastMCP server mounted at `POST /mcp/agent-memory` (Streamable HTTP). Agents
record and search structured learnings keyed by `(repo, pr_number, agent_id)`.
6 tools. Postgres tsvector full-text search ranked by `ts_rank_cd`.

## Endpoint

| Field | Value |
|---|---|
| Path | `POST /mcp/agent-memory` |
| Setup page | https://api.neura.abhirupghosh.com/mcp/agent-memory/setup |
| Transport | Streamable HTTP (FastMCP) |
| Source | [`src/neura/agent_workbench/`][src] |
| Auth | bearer (`API_AUTH_TOKEN` for reads; per-user for writes) |
| Audience | agents in this and external repos |

## Tools

| Tool | Purpose |
|---|---|
| `record_learning` | Insert a learning. `kind` ∈ root_cause/pattern/surprise/gotcha/decision/reference. `severity` ∈ info/warn/blocker. `tags: TEXT[]`. |
| `search_learnings` | Full-text search with `ts_rank_cd` when query set; `created_at DESC` otherwise. Supports `tags_any` + `tags_all`. |
| `list_learnings_for_pr` | All learnings for one `(repo, pr_number)`. |
| `get_learning` | Single learning by id. |
| `delete_learning` | Remove a learning. |
| `tag_learning` | Idempotent add/remove via `array_agg(DISTINCT)`. |

## Storage

- Postgres schema: `agent_workbench`. Table: `agent_learning`.
- Full-text search index on `tsvector(content, tags)`.

## Auth posture

- **Reads** (`search_learnings`, `list_learnings_for_pr`, `get_learning`) accept shared `API_AUTH_TOKEN`.
- **Writes** (`record_learning`, `delete_learning`, `tag_learning`) require per-user bearer.

## Governing decisions

- [ADR-0003 — MCP transport](../../decisions/0003-mcp-transport.md)
- [ADR-0009 — FastMCP mounts](../../decisions/0009-fastmcp-mounts.md)

## Failure modes

- `401` — bearer missing.
- `403` — write with shared `API_AUTH_TOKEN`.
- `422` — invalid `kind` / `severity` enum.

## Related

- [Hosted PR-evidence MCP](hosted-pr-evidence.md) — companion server.
- In-tree client setup: [`src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md`][setup].

[src]: ../../../src/neura/agent_workbench/
[setup]: ../../../src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md

