---
doc_id: encyclopedia.db.memories
title: '`memories` Table'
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
human_summary: Scoped persistent memory rows (user / project / repo) read by agents
  during sessions.
machine_summary: Migration 001 creates memories; rows scoped by (scope_kind, scope_id,
  key); written by the writeback path in src/neura/memory/.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- memory
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.memory
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/memories.md
  html: docs/encyclopedia/db/memories.html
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

# `memories` table

> **Companion HTML:** [memories.html](memories.html)

Scoped key/value memory. Scopes include `user`, `project`, `repo`. Read on session start to seed context; written via the memory writeback subsystem.

## Source of truth

- Migration: [`001_initial_schema.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `scope_kind` | STRING — user | project | repo |
| `scope_id` | STRING |
| `key` | STRING |
| `value` | TEXT |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `(scope_kind, scope_id, key) UNIQUE`

## RLS posture

Scope enforced in app.

## Governing decisions

- (none recorded yet)

## Related

- [Memory reference](../../reference/memory.md)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py

