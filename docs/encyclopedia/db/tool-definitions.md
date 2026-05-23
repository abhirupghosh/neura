---
doc_id: encyclopedia.db.tool-definitions
title: '`tool_definitions` Table'
section: encyclopedia
type: schema-table
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Registered tools available to agents — name, JSON schema, budget metadata.
machine_summary: Migration 001 creates tool_definitions; populated at startup by the
  tool registry; consulted by the budget gate before each call.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- agents
- tools
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.tools
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/tool-definitions.md
  html: docs/encyclopedia/db/tool-definitions.html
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

# `tool_definitions` table

> **Companion HTML:** [tool_definitions.html](tool_definitions.html)

Tool catalog. Each row is a callable surface exposed to agents (file ops, shell, MCP tools, etc.) with its JSON schema + budget metadata.

## Source of truth

- Migration: [`001_initial_schema.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `name` | STRING PK |
| `schema` | JSONB |
| `budget_kind / budget_limit` | STRING / INT |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `PK on `name``

## RLS posture

Global registry.

## Governing decisions

- (none recorded yet)

## Related

- [Tools reference](../../reference/tools.md)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py

