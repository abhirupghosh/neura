---
doc_id: encyclopedia.db.tasks
title: '`tasks` Table'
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
human_summary: Tasks created by the orchestrator or external triggers — name, status,
  owner, optional session linkage.
machine_summary: Migration 001 creates tasks; rows drive the /api/tasks endpoint and
  the orchestrator queue.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- orchestrator
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.agent-sessions
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/tasks.md
  html: docs/encyclopedia/db/tasks.html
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

# `tasks` table

> **Companion HTML:** [tasks.html](tasks.html)

Work items the orchestrator tracks. A task may spawn one or more agent sessions; status reflects the overall task state.

## Source of truth

- Migration: [`001_initial_schema.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `title / description` | STRING / TEXT |
| `status` | STRING — pending | running | succeeded | failed |
| `session_id` | FK -> agent_sessions.session_id NULLABLE |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `session_id` -> `agent_sessions.session_id` NULLABLE

## Indexes

- `(status, created_at)`

## RLS posture

Per-user via metadata.

## Governing decisions

- (none recorded yet)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py

