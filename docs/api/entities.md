---
doc_id: api.entities
title: Entities Router — /entities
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
human_summary: 'Reference for /entities: read-only access to org-brain entity rows.
  Returns canonicalized person/org/repo/identity entities scoped to the caller''s
  tenant.'
machine_summary: FastAPI router mounted at /entities; bearer or session auth; reads
  from the entities table with tenant scoping; no writes (writes flow via the ingestion
  pipeline).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- org-brain
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.entities
  - encyclopedia.db.entities-personal
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.admin-orchestration
disclosure_group: reference
source_paths:
  md: docs/api/entities.md
  html: docs/api/entities.html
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

# Entities Router — /entities

> **Companion HTML:** [entities.html](entities.html)

Read-only access to org-brain canonical entities. Returns rows from the `entities`
table scoped to the caller's tenant. Writes flow exclusively through the org-brain
ingestion pipeline — not the API.

## Mount

| Field | Value |
|---|---|
| Prefix | `/entities` (mounted under `/api` via `api_router.include_router`) |
| Source | [`src/neura/server/api_entities.py`][src] |
| Auth | bearer/session |
| Audience | engineer, agent |

## Routes

Consult [source][src] for the exact decorator list. Typical surface:

- `GET /api/entities/{entity_id}` — single fetch with tenant check.
- `GET /api/entities?type=…&limit=…` — list by type with cursor pagination.

## Schemas

- `EntityResponse` — `id`, `type`, `canonical_id`, `display_name`, `metadata`, `tenant_id`, `created_at`.

## Failure modes

- `401` — auth missing.
- `403` — entity belongs to a different tenant.
- `404` — entity not visible.

## Backing tables

- `entities` — public, RLS-scoped canonical entities.
- `entities_personal` — per-user private entities; not exposed via this router.

[src]: ../../src/neura/server/api_entities.py

