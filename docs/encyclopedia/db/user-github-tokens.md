---
doc_id: encyclopedia.db.user-github-tokens
title: '`user_github_tokens` Table'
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
human_summary: Per-user GitHub OAuth (deprecated by GitHub App) OAuth tokens — one
  row per (user_id, provider) tuple. Stored encrypted at rest.
machine_summary: Table user_github_tokens created in migration 016_user_github_tokens.py;
  holds access_token / refresh_token / expires_at / scopes for the calling user's
  GitHub OAuth (deprecated by GitHub App) authorization.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- auth
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.users
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/user-github-tokens.md
  html: docs/encyclopedia/db/user-github-tokens.html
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

# `user_github_tokens` table

> **Companion HTML:** [user_github_tokens.html](user_github_tokens.html)

Per-user GitHub OAuth (deprecated by GitHub App) authorization. Each row holds the access token, refresh token, expiry, and OAuth scopes for one user. Tokens are encrypted at rest; the row is overwritten on refresh.

## Source of truth

- Migration: [`016_user_github_tokens.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `user_id` | STRING(36) FK -> users.id, PK component |
| `access_token` | TEXT NOT NULL — encrypted |
| `refresh_token` | TEXT NULLABLE — encrypted |
| `expires_at` | DateTime NULLABLE |
| `scopes / metadata` | TEXT / JSONB — provider-specific |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id` ON DELETE CASCADE

## Indexes

- `PK on `user_id``

## RLS posture

Per-user (not tenant). Reads/writes scoped via `user_id` in application code.

## Governing decisions

- (none recorded yet)

## Related

- [GitHub OAuth (deprecated by GitHub App) API](../../api/github-oauth.md)

[mig]: ../../../src/neura/db/migrations/versions/016_user_github_tokens.py

