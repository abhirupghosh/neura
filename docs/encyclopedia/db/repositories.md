---
doc_id: encyclopedia.db.repositories
title: '`repositories` Table'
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
human_summary: Configured repos the platform knows about — owner/name, settings, default
  branch.
machine_summary: Migration 001 creates repositories; rows drive the `/api/repos/{owner}/{name}`
  config surface and webhook routing.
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
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.github-app-installations
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/repositories.md
  html: docs/encyclopedia/db/repositories.html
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

# `repositories` table

> **Companion HTML:** [repositories.html](repositories.html)

Configured repos. Each row holds default branch, settings JSON, optional install binding. Webhook fanout uses this to choose which agent instance to forward to.

## Source of truth

- Migration: [`001_initial_schema.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `owner / name` | STRING NOT NULL — unique together |
| `default_branch` | STRING |
| `settings` | JSONB |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `UNIQUE (owner, name)`

## RLS posture

Global registry.

## Governing decisions

- (none recorded yet)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py

