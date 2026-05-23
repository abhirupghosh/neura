---
doc_id: api.design-system
title: Design System Router — /design-system (HTTP)
section: api
type: api-route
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
human_summary: 'Reference for /api/design-system: HTTP routes that mirror the hosted
  MCP. Read paths (components/sections/screens/pages/flows/tokens) are bearer-or-shared-auth;
  write paths require per-user bearer.'
machine_summary: FastAPI router at /api/design-system; bearer auth (shared API_AUTH_TOKEN
  for reads; per-user token for writes); CRUD + introspection over the design-system
  Postgres; companion to the design-system MCP server.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- design-system
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.users
  governed_by:
  - decisions.0010-design-system-nested-sections
  - decisions.0003-mcp-transport-streamable-http
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.mcp.hosted-design-system
disclosure_group: reference
source_paths:
  md: docs/api/design-system.md
  html: docs/api/design-system.html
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

# Design System Router — /api/design-system (HTTP)

> **Companion HTML:** [design-system.html](design-system.html)

HTTP companion to the hosted [design-system MCP](../reference/mcp/hosted-design-system.md).
Same data, same Postgres role split — reads with the shared `API_AUTH_TOKEN`, writes
with a per-user bearer.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/design-system` |
| Source | [`src/neura/design_system/router.py`][src] |
| Auth | bearer (`api_auth_dependency`) — reads accept shared token; writes require per-user |
| Audience | engineer, agent |

## Routes (selected — full list in source)

Reads:

- `GET /api/design-system/health` — schema/migrations health.
- `GET /api/design-system/config` — current schema config.
- `GET /api/design-system/components[/{slug}[/full|/stories]]` — components + their full block tree + Storybook stories.
- `GET /api/design-system/sections[/{slug}[/full]]`.
- `GET /api/design-system/screens[/{slug}[/full]]`.
- `GET /api/design-system/pages[/{slug}[/full]]`.
- `GET /api/design-system/flows[/{slug}[/full]]`.
- `GET /api/design-system/tokens/families[/{family}]`, `GET /tokens/{token_id}`.
- `GET /api/design-system/sequences[/{slug}]`.
- `GET /api/design-system/prototypes` + `PATCH /prototypes/{id}`.
- `GET /api/design-system/code/{code_id}` — block code blob.

Writes (per-user bearer required):

- `POST/PATCH/DELETE /api/design-system/components`, `/sections`, `/screens`, `/pages`, etc.

## Schemas

Defined in [`src/neura/design_system/models.py`][models]: `Component`, `ComponentFull`,
`ComponentStories`, `Section`, `SectionFull`, `Screen`, `ScreenFull`, `Page`, `PageFull`,
`Flow`, `FlowFull`, `Token`, `ActionSequence`, `Prototype`, `BlockCode`, `HealthReport`,
`DesignSystemConfig`.

## Failure modes

- `401` — bearer missing.
- `403` — write attempted with the shared `API_AUTH_TOKEN` (only per-user bearer permits writes).
- `404` — block / token not found.
- `409` — natural-key conflict on create.
- `422` — invalid body.

## Governing decisions

- [ADR-0010 — design-system schema v2](../decisions/0010-design-system-schema-v2.md)
- [ADR-0003 — MCP transport (FastMCP)](../decisions/0003-mcp-transport.md)

## Related

- [Hosted design-system MCP](../reference/mcp/hosted-design-system.md) — same data, MCP transport.

[src]: ../../src/neura/design_system/router.py
[models]: ../../src/neura/design_system/models.py

