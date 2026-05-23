---
doc_id: encyclopedia.db.project-integrations
title: '`project_integrations` Table'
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
human_summary: Per-project integration bindings (provider + external_id + metadata).
machine_summary: Migration 017 creates project_integrations; one row per (project_id,
  provider, external_id); covers Linear/Slack/GitHub bindings.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- projects
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.projects
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/project-integrations.md
  html: docs/encyclopedia/db/project-integrations.html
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

# `project_integrations` table

> **Companion HTML:** [project_integrations.html](project_integrations.html)

Each row binds a project to an external entity in one of the supported providers (Linear team, Slack channel, GitHub repo, etc.). `metadata` JSONB carries provider-specific fields.

## Source of truth

- Migration: [`017_project_integrations.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | STRING(36) PK |
| `project_id` | STRING(36) FK -> projects.id ON DELETE CASCADE |
| `provider` | STRING — linear | slack | github | … |
| `external_id` | STRING — provider-side identifier |
| `metadata` | JSONB / TEXT — provider-specific payload |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `project_id` -> `projects.id` ON DELETE CASCADE

## Indexes

- `consult migration`

## RLS posture

Reads scoped through projects table membership.

## Governing decisions

- (none recorded yet)

## Related

- [Projects API](../../api/projects.md)

[mig]: ../../../src/neura/db/migrations/versions/017_project_integrations.py

