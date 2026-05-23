---
doc_id: encyclopedia.db.project-members
title: '`project_members` Table'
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
human_summary: Membership rows binding users to projects with a role.
machine_summary: Migration 024 creates project_members; composite PK (project_id,
  user_id) with role enum.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- projects
- auth
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.projects
  - encyclopedia.db.users
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/project-members.md
  html: docs/encyclopedia/db/project-members.html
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

# `project_members` table

> **Companion HTML:** [project_members.html](project_members.html)

Per-project membership rows. Role enum gates the API: owners can write project metadata + manage members; members can read and use integrations.

## Source of truth

- Migration: [`024_project_members.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `project_id` | STRING(36) FK -> projects.id, PK component |
| `user_id` | STRING(36) FK -> users.id, PK component |
| `role` | STRING — owner | member |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `project_id` -> `projects.id` ON DELETE CASCADE
- `user_id` -> `users.id` ON DELETE CASCADE

## Indexes

- `PK on (project_id, user_id)`

## RLS posture

Reads scoped by project membership in app code.

## Governing decisions

- (none recorded yet)

## Related

- [Project Members API](../../api/project-members.md)

[mig]: ../../../src/neura/db/migrations/versions/024_project_members.py

