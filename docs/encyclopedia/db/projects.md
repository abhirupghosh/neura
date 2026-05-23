---
doc_id: encyclopedia.db.projects
title: '`projects` Table'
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
human_summary: Projects are the unit of work — name, description, owner_user_id, optional
  Linear team binding.
machine_summary: Migration 002_add_project.py creates projects; row holds workspace-scoped
  project metadata; FKs to users.id.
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
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.project-integrations
  - encyclopedia.db.project-members
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/projects.md
  html: docs/encyclopedia/db/projects.html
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

# `projects` table

> **Companion HTML:** [projects.html](projects.html)

Project rows tie together a Linear team binding, Slack channel binding, and one or more GitHub repos through `project_integrations`. Each project has an owner_user_id (set on create).

## Source of truth

- Migration: [`002_add_project.py (+ 009 for linear_team_id, 018 for FKs)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | STRING(36) PK |
| `name / description` | user-facing labels |
| `owner_user_id` | STRING(36) FK -> users.id |
| `linear_team_id` | STRING(36) NULLABLE — set if project is bound to a Linear team |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `owner_user_id` -> `users.id`

## Indexes

- `consult migrations`

## RLS posture

Visibility scoped to members via project_members; enforced in app code.

## Governing decisions

- (none recorded yet)

## Related

- [Projects API](../../api/projects.md)
- [project_members](project-members.md)
- [project_integrations](project-integrations.md)

[mig]: ../../../src/neura/db/migrations/versions/002_add_project.py (+ 009 for linear_team_id, 018 for FKs)

