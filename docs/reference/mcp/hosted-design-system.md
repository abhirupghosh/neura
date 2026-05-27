---
doc_id: reference.mcp.hosted-design-system
title: Hosted MCP — Design System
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
human_summary: Hosted MCP at /mcp/design-system — 62 tools covering reads + writes
  against the design-system Postgres. Shared API_AUTH_TOKEN unlocks reads; per-user
  bearer unlocks writes.
machine_summary: FastMCP server mounted at /mcp/design-system (Streamable HTTP); 26
  read tools + 21 writes + introspection + refresh + setup; auth gated by shared API_AUTH_TOKEN
  (reads) or per-user bearer (writes).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- mcp
- design-system
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0010-design-system-nested-sections
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.design-system
  - api.me
disclosure_group: reference
source_paths:
  md: docs/reference/mcp/hosted-design-system.md
  html: docs/reference/mcp/hosted-design-system.html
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

# Hosted MCP — Design System

> **Companion HTML:** [hosted-design-system.html](hosted-design-system.html)

FastMCP server mounted at `POST /mcp/design-system` (Streamable HTTP). 62 tools
covering reads + writes against the design-system Postgres database. Companion to the
HTTP API at [`/api/design-system`](../../api/design-system.md).

## Endpoint

| Field | Value |
|---|---|
| Path | `POST /mcp/design-system` |
| Setup page | https://api.neura.abhirupghosh.com/mcp/design-system/setup |
| Transport | Streamable HTTP (FastMCP) |
| Source | [`src/neura/design_system/mcp_server.py`][src] |
| Auth | bearer (`API_AUTH_TOKEN` for reads; per-user token for writes) |
| Audience | external Claude Code + Codex agents (`design-system-schema`, `neura-frontend`), internal flows |

## Tool surface (62 total)

**Reads (26):** `search_components`, `get_section`, `get_canonical_image`,
`search_schema_docs`, plus per-block `list_*`/`get_*` for components, sections,
screens, pages, flows, tokens, sequences, prototypes, and stories. All reads
default to `status='approved'`; pass `include_drafts=true` during bootstrap to see
draft blocks.

**Writes (21):**

- 12 create/add: `create_component`, `create_section`, `create_screen`,
  `create_page`, `create_flow`, `create_token`, `add_section_component`, etc.
- 1 batch composition: `set_children` — reconciles a parent's child list.
- 1 bulk seed: `seed_block_graph` — lands a full block tree in one transaction
  with natural-key idempotency.
- 1 lifecycle: `submit_for_review` (draft → proposed).
- 1 natural-key token patch: `update_token`.
- 1 prototype promotion: `promote_prototype_to_canonical`.
- 1 block-code write: `set_block_code`.
- 3 shotgun writes: `trigger_shotgun`, `submit_prototype_feedback`, ...

**Deletes (7 + 4):** 7 block deletes (`delete_component`, …, `delete_token` — soft
sets `status='deprecated'`; hard issues `DELETE FROM` with FK protection) plus 4
link removes (`remove_section_component`, …, re-densify positions atomically).

**Introspection (2):** `fetch_docs`, `list_block_schemas`.

**Refresh (1):** `refresh_views` — refreshes materialized views; per-user-gated.

**Resources:** `design-system://schema-doc`, `design-system://agent-guide`,
`design-system://field-docs`.

## Auth posture

- **Reads** accept the shared `API_AUTH_TOKEN` or any per-user token.
- **Writes** require a per-user bearer minted via [`/api/me/api-token`](../../api/me.md).
- **`refresh_views`** is per-user-gated but available to every authenticated
  Neura user.

## Setup guide

External agents (Claude Code, Codex) wire this in via the public setup URL.
The full in-tree client-setup doc is at
[`src/neura/design_system/docs/MCP_CLIENT_SETUP.md`][setup].

## Governing decisions

- [ADR-0010 — Design-system schema v2](../../decisions/0010-design-system-schema-v2.md)
- [ADR-0003 — MCP transport (FastMCP Streamable HTTP)](../../decisions/0003-mcp-transport.md)
- [ADR-0009 — FastMCP mounts inside FastAPI](../../decisions/0009-fastmcp-mounts.md)

## Failure modes

- `401` — bearer missing.
- `403` — write attempted with shared API_AUTH_TOKEN; OR `refresh_views` without per-user.
- `409` — natural-key conflict on create.
- `422` — bad input.

## Related

- [Design System HTTP API](../../api/design-system.md)
- [Me API (per-user token mint)](../../api/me.md)

[src]: ../../../src/neura/design_system/mcp_server.py
[setup]: ../../../src/neura/design_system/docs/MCP_CLIENT_SETUP.md

