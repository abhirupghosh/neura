---
doc_id: encyclopedia.db.github-app-installations
title: '`github_app_installations` Table'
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
human_summary: One row per GitHub App installation observed (org or user). Tracks
  installation_id, account, repository_selection, permissions, suspended_at.
machine_summary: Migration 019 creates github_app_installations; PK installation_id
  (BigInt). Updated by /api/github-app/installations and by GitHub installation webhooks.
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
  - encyclopedia.db.github-app-config
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.user-github-installations
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/github-app-installations.md
  html: docs/encyclopedia/db/github-app-installations.html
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

# `github_app_installations` table

> **Companion HTML:** [github_app_installations.html](github_app_installations.html)

One row per GitHub App installation observed. Created during the install callback OR by GitHub installation webhooks. `repository_selection = 'all' | 'selected'` and `permissions` (JSON text) describe what the app can do on that installation.

## Source of truth

- Migration: [`019_github_app_tables.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `installation_id` | BIGINT PK (no autoincrement; GitHub-assigned) |
| `account_login / account_id / account_type` | STRING(255) / BIGINT / STRING(20) — User or Organization |
| `repository_selection` | STRING(20) NOT NULL DEFAULT 'all' |
| `permissions` | TEXT NOT NULL — JSON-encoded scopes |
| `suspended_at` | DateTime NULLABLE |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `PK on `installation_id``

## RLS posture

Not tenant-scoped — globally observable installations.

## Governing decisions

- [ADR-0016](../../decisions/adr-0016.md)

## Related

- [GitHub App API](../../api/github-app.md)

[mig]: ../../../src/neura/db/migrations/versions/019_github_app_tables.py

