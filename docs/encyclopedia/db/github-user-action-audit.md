---
doc_id: encyclopedia.db.github-user-action-audit
title: '`github_user_action_audit` Table'
section: encyclopedia
type: schema-table
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-11-18'
last_updated: '2026-11-18'
last_reviewed_at: '2026-11-18'
review_due_at: '2027-02-16'
review_cadence: 90d
human_summary: Audit log of every GitHub write Neura attempted as a user (approve, merge, comment, resolve, ...), success or failure. Metadata only.
machine_summary: Table github_user_action_audit from migration 097_user_github_tokens.py; one append-only row per attempted /api/github-user action with user_id, github_login, action, repo, pr_number, target, outcome ok|rejected|error, status_code and non-sensitive JSONB detail (no tokens, no comment bodies).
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
  - encyclopedia.db.user-github-tokens
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/github-user-action-audit.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: created
  summary: Authored with migration 097.
  content_changed: true
  reviewers: []
  related_pr: null
---

# `github_user_action_audit` table

One row per GitHub write Neura attempted as a user through
[`/api/github-user`](../../api/github-user.md), successful or not, plus connect and
disconnect.

## Source of truth

- Migration: [`097_user_github_tokens.py`][mig]
- Repository: `src/neura/db/repositories/github_user_action_audit_repo.py`

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id` | VARCHAR(36) FK -> users.id ON DELETE CASCADE |
| `github_login` | GitHub account the action ran as (NULL when not connected) |
| `action` | `merge`, `approve`, `request_changes`, `comment`, `reply`, `resolve_thread`, `unresolve_thread`, `request_reviewers`, `convert_to_draft`, `ready_for_review`, `close`, `reopen`, `connect`, `disconnect` |
| `repo` / `pr_number` / `target` | `owner/repo`, PR number, thread node id when relevant |
| `outcome` | `ok`, `rejected` or `error` (CHECK) |
| `status_code` | HTTP status Neura returned |
| `detail` | JSONB: merge method, SHAs, GitHub ids, error code, `body_chars`. Never tokens or bodies. |
| `created_at` | timestamp |

## Indexes

- `ix_github_user_action_audit_user_time` (`user_id`, `created_at`)
- `ix_github_user_action_audit_pr_time` (`repo`, `pr_number`, `created_at`)

## RLS posture

Per-user (not tenant); written by the API layer only. Audit writes are best effort and
never fail the action. Rows are deleted with their user.

[mig]: ../../../src/neura/db/migrations/versions/097_user_github_tokens.py
