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
last_updated: '2026-11-18'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Per-user GitHub App user access tokens (act on GitHub as the signed-in
  user from PR review screens). One row per Neura user, ciphertext only.
machine_summary: Table user_github_tokens recreated in migration 097_user_github_tokens.py
  (the migration-016 OAuth table was dropped in 020). Fernet ciphertext of the ghu_ access
  and ghr_ refresh tokens with expiries, GitHub account id/login, issuing App client_id,
  status active|reconnect_required. Read/written only by neura.github.user_tokens.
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
  related_to:
  - api.github-user
  - encyclopedia.db.github-user-action-audit
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/user-github-tokens.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: updated
  summary: Rewritten for migration 097 (GitHub App user access tokens); the migration-016 table was dropped in 020.
  content_changed: true
  reviewers: []
  related_pr: null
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

Per-user GitHub App user access tokens. PR review screens use them to approve,
comment, resolve and merge as the signed-in user ([`/api/github-user`](../../api/github-user.md)).
One row per Neura user. The table name was used earlier by migration 016 for a
classic OAuth token store; migration 020 dropped that table and 097 recreated the
name with this schema.

## Source of truth

- Migration: [`097_user_github_tokens.py`][mig]
- Repository: `src/neura/db/repositories/user_github_token_repo.py` (raw SQL)
- Only `neura.github.user_tokens` decrypts the token columns.

## Key columns

| Column | Notes |
|---|---|
| `user_id` | VARCHAR(36) PK, FK -> users.id ON DELETE CASCADE |
| `github_user_id` | BIGINT NOT NULL, unique (one GitHub account per Neura user) |
| `github_login` | TEXT NOT NULL |
| `client_id` | GitHub App client id that issued the token |
| `access_token_encrypted` | Fernet ciphertext (`GITHUB_TOKEN_ENCRYPTION_KEY`) |
| `access_token_expires_at` | NULL for non-expiring tokens |
| `refresh_token_encrypted` | Fernet ciphertext, NULL when the App issues no refresh token |
| `refresh_token_expires_at` | NULL when unknown |
| `status` | `active` or `reconnect_required` (CHECK) |
| `status_reason` | Fixed code, e.g. `refresh_rejected`, `token_rejected`, `app_changed` |
| `last_refreshed_at` | set by a token refresh, NULL after a connect |
| `created_at` | when this connection was made: every connect (upsert) restarts it, a refresh keeps it, so it marks one GitHub authorization |
| `updated_at` | last write of any kind |

## Indexes and constraints

- PK on `user_id`; `uq_user_github_tokens_github_user` on `github_user_id`.

## RLS posture

Per-user (not tenant). Access is scoped by `user_id` in application code. Refresh
takes `SELECT ... FOR UPDATE` on the row because GitHub refresh tokens are single use.
Disconnect deletes the row; admin purge deletes it too.

## Related

- [`github_user_action_audit`](github-user-action-audit.md)
- [Act on GitHub as yourself API](../../api/github-user.md)

[mig]: ../../../src/neura/db/migrations/versions/097_user_github_tokens.py
