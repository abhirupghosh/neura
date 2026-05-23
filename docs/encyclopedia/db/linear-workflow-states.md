---
doc_id: encyclopedia.db.linear-workflow-states
title: '`linear_workflow_states` Table'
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
human_summary: Local cache table for Linear — linear_workflow_states.
machine_summary: Migration 008_linear_cache_tables.py; cache of Linear entities for
  fast lookup and offline reads.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- linear-integration
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.linear-oauth-config
  - encyclopedia.db.user-linear-tokens
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/linear-workflow-states.md
  html: docs/encyclopedia/db/linear-workflow-states.html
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

# `linear_workflow_states` table

> **Companion HTML:** [linear_workflow_states.html](linear_workflow_states.html)

Local cache of Linear workflow states per team. Rows are upserted on read-through and via Linear webhooks; staleness is acceptable — clients re-read on demand.

## Source of truth

- Migration: [`008_linear_cache_tables.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id (external)` | Linear-assigned UUID, PK |
| `name / key / state` | indexable display fields |
| `payload` | JSONB raw snapshot from Linear API |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `consult migration for exact indexes`

## RLS posture

Not tenant-scoped (per-user caches are denormalized via tokens).

## Governing decisions

- (none recorded yet)

## Related

- [Linear API](../../api/linear.md)
- [Linear webhook](../../api/webhook-linear.md)

[mig]: ../../../src/neura/db/migrations/versions/008_linear_cache_tables.py

