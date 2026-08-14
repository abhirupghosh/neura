---
doc_id: reference.mcp.hosted-pr-evidence
title: Hosted MCP — PR Evidence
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
human_summary: Hosted MCP at /mcp/pr-evidence — 7 tools for linking PRs to Linear
  tickets and uploading screenshots/videos/logs/JSON to Cloudflare R2.
machine_summary: FastMCP server mounted at /mcp/pr-evidence (Streamable HTTP); 7 tools
  (link, unlink, get_pr_context, upload, list, get, delete); R2-backed evidence storage;
  per-user bearer for writes.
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
  - decisions.0008-cloudflare-r2-for-agent-evidence
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.mcp.hosted-agent-memory
  - api.me
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/hosted-pr-evidence.md
  html: docs/reference/mcp/hosted-pr-evidence.html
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

# Hosted MCP — PR Evidence

> **Deleted.** Production no longer serves `/mcp/pr-evidence`. Point
> clients at [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup).
> This page is historical.

> **Companion HTML:** [hosted-pr-evidence.html](hosted-pr-evidence.html)

FastMCP server mounted at `POST /mcp/pr-evidence` (Streamable HTTP). Agents
attach a Linear ticket to a `(repo, pr_number)` pair and upload evidence
(screenshots, e2e videos, logs, JSON) to Cloudflare R2 via base64 (25 MB
decoded cap). 7 tools.

## Endpoint

| Field | Value |
|---|---|
| Path | `POST /mcp/pr-evidence` |
| Setup page | https://api.neura.abhirupghosh.com/mcp/pr-evidence/setup |
| Transport | Streamable HTTP (FastMCP) |
| Source | [`src/neura/agent_workbench/`][src] |
| Auth | bearer (`API_AUTH_TOKEN` for reads; per-user for writes) |
| Audience | agents in this and external repos |

## Tools

| Tool | Purpose |
|---|---|
| `link_pr_ticket` | Bind `(repo, pr_number)` to a Linear ticket. |
| `unlink_pr_ticket` | Remove the binding. |
| `get_pr_context` | SessionStart bundle: linked ticket + counts + last 5 evidence/learnings. |
| `upload_evidence` | Upload base64-encoded blob (≤25 MB) to R2; persist `pr_evidence` row. |
| `list_evidence` | Filter by `kind` / `agent_id` / `tags`. |
| `get_evidence` | Returns a short-lived presigned GET URL when the bucket is private. |
| `delete_evidence` | Remove a `pr_evidence` row (and optionally the R2 object). |

R2 keys: `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`.

## Storage

- Cloudflare R2 bucket configured via `R2_*` settings (see [config reference](../config.md)).
- Postgres schema: `agent_workbench`. Table: `pr_evidence`.

## Auth posture

- **Reads** (`get_pr_context`, `list_evidence`, `get_evidence`) accept shared `API_AUTH_TOKEN`.
- **Writes** (`link_pr_ticket`, `unlink_pr_ticket`, `upload_evidence`, `delete_evidence`) require per-user bearer.

## Governing decisions

- [ADR-0008 — R2 evidence storage](../../decisions/0008-r2-evidence-storage.md)
- [ADR-0003 — MCP transport](../../decisions/0003-mcp-transport.md)
- [ADR-0009 — FastMCP mounts](../../decisions/0009-fastmcp-mounts.md)

## Failure modes

- `401` — bearer missing.
- `403` — write attempted with shared `API_AUTH_TOKEN`.
- `413` — upload exceeds 25 MB decoded.
- `5xx` — R2 transport failure (caller should retry).

## Related

- [Hosted agent-memory MCP](hosted-agent-memory.md) — companion server in the same scheme.
- In-tree client setup: [`src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md`][setup].
- Drop-in CLAUDE.md snippet: [`docs/integrations/neura-mcp-claude-md-snippet.md`][snippet].

[src]: ../../../src/neura/agent_workbench/
[setup]: ../../../src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md
[snippet]: ../../integrations/neura-mcp-claude-md-snippet.md

