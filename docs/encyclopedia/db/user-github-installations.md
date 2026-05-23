---
doc_id: encyclopedia.db.user-github-installations
title: '`user_github_installations` Table'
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
human_summary: Per-user binding of a primary GitHub App installation_id. Lets the
  app pick which installation to use when acting on the user's behalf.
machine_summary: Migration 019 creates user_github_installations; one row per (user_id,
  installation_id) with `is_primary` flag; FK to users.id and github_app_installations.installation_id.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- github-integration
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.users
  - encyclopedia.db.github-app-installations
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/user-github-installations.md
  html: docs/encyclopedia/db/user-github-installations.html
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

# `user_github_installations` table

> **Companion HTML:** [user_github_installations.html](user_github_installations.html)

Binds users to the GitHub App installations they can act through. `is_primary` marks the default installation used when the user has more than one.

## Source of truth

- Migration: [`019_github_app_tables.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `user_id` | STRING(36) FK -> users.id |
| `installation_id` | BIGINT FK -> github_app_installations.installation_id |
| `is_primary` | BOOLEAN NOT NULL DEFAULT FALSE |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id` ON DELETE CASCADE
- `installation_id` -> `github_app_installations.installation_id`

## Indexes

- `PK on (user_id, installation_id)`

## RLS posture

Per-user; reads scoped via `user_id`.

## Governing decisions

- [ADR-0016](../../decisions/adr-0016.md)

## Related

- [GitHub App API](../../api/github-app.md)

[mig]: ../../../src/neura/db/migrations/versions/019_github_app_tables.py

