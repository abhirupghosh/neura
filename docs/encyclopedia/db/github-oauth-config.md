---
doc_id: encyclopedia.db.github-oauth-config
title: '`github_oauth_config` Table'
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
human_summary: DROPPED. Pre-GitHub-App OAuth config (migration 015 created, migration
  020 dropped). Superseded by github_app_config.
machine_summary: Migration 015_github_oauth_config.py created github_oauth_config;
  dropped in 020_drop_github_oauth_tables.py. Superseded by ADR-0016 (GitHub App auth).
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
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by:
  - encyclopedia.db.github-app-config
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/github-oauth-config.md
  html: docs/encyclopedia/db/github-oauth-config.html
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

# `github_oauth_config` table

> **Companion HTML:** [github_oauth_config.html](github_oauth_config.html)

Pre-GitHub-App OAuth client config. **Dropped** in migration `020_drop_github_oauth_tables.py`. Retained as a doc to explain references in historic code paths. Use [`github_app_config`](github-app-config.md) instead.

## Source of truth

- Migration: [`015_github_oauth_config.py (created); 020_drop_github_oauth_tables.py (dropped)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `(dropped)` | see migration 020 |

## Foreign keys

- (none)

## Indexes

- (PK only)

## RLS posture

N/A (table no longer exists).

## Governing decisions

- [ADR-0016](../../decisions/adr-0016.md)

## Related

- [github_app_config](github-app-config.md)

[mig]: ../../../src/neura/db/migrations/versions/015_github_oauth_config.py (created); 020_drop_github_oauth_tables.py (dropped)

