---
doc_id: encyclopedia.db.user-api-tokens
title: '`user_api_tokens` Table'
section: encyclopedia
type: schema-table
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-14'
last_updated: '2026-08-14'
last_reviewed_at: '2026-08-14'
review_due_at: '2026-11-14'
review_cadence: 90d
human_summary: Hashed personal API tokens. One user may hold up to 10 active rows.
machine_summary: Migration 071 creates user_api_tokens. SHA-256 of the raw bearer is the unique lookup
  key. Auth joins this table from UserRepository.get_by_api_token.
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
  governed_by:
  - decisions.0004-better-auth-and-per-user-tokens
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.me
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/user-api-tokens.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - existing frontmatter
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-08-14'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# `user_api_tokens` table

Hashed personal API tokens. Replaces the singleton `users.api_token` column as
the write path for new mints. Auth looks up the SHA-256 here first. A matching
hash is terminal: revoked rows and inactive users are denied. Only an unknown
hash falls back to leftover `users.api_token` so un-backfilled rows still work.
Revoke-one also clears that leftover column when it is the same secret.

## Source of truth

- Migration: [`071_user_api_tokens.py`][mig]
- Model: [`src/neura/db/models/user_api_token.py`][model]
- Repository: [`src/neura/db/repositories/user_api_token_repo.py`][repo]

## Key columns

| Column | Notes |
|---|---|
| `id` | STRING(36) PK |
| `user_id` | STRING(36) FK → `users.id` ON DELETE CASCADE |
| `name` | STRING(64) NOT NULL — operator label, default `Untitled token` |
| `token_hash` | STRING(64) UNIQUE — SHA-256 hex of the raw bearer |
| `fingerprint` | STRING(12) — `token_hash[:12]`, safe to display |
| `issued_at` | timestamptz NOT NULL |
| `last_used_at` | timestamptz NULL — stamped at most every 5 minutes on auth |
| `revoked_at` | timestamptz NULL — soft revoke; hash stays unique |
| `created_at` | timestamptz NOT NULL |

## Indexes

- `uq_user_api_tokens_token_hash`
- `ix_user_api_tokens_user_issued` on `(user_id, issued_at DESC)`

## Caps

Application-enforced: 10 rows with `revoked_at IS NULL` per `user_id`.

[mig]: ../../../src/neura/db/migrations/versions/071_user_api_tokens.py
[model]: ../../../src/neura/db/models/user_api_token.py
[repo]: ../../../src/neura/db/repositories/user_api_token_repo.py
