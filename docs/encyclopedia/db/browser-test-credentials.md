---
doc_id: encyclopedia.db.browser-test-credentials
title: '`browser_test_credentials` Table'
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
human_summary: Per-user encrypted credentials browser tests can inject (basic auth,
  login forms, API keys).
machine_summary: Migration 002 creates browser_test_credentials; encrypted_payload
  column stores opaque ciphertext; one row per (user_id, label).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- browser-testing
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
  md: docs/encyclopedia/db/browser-test-credentials.md
  html: docs/encyclopedia/db/browser-test-credentials.html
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

# `browser_test_credentials` table

> **Companion HTML:** [browser_test_credentials.html](browser_test_credentials.html)

Per-user secrets used in browser-test runs. Stored as ciphertext (encryption key managed application-side; see `src/neura/browser/crypto.py`).

## Source of truth

- Migration: [`002_browser_testing.py (+ 004 user_id FK)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id` | FK -> users.id |
| `provider` | STRING — basic_auth | login_form | api_key |
| `label` | STRING |
| `encrypted_payload` | TEXT |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id` ON DELETE CASCADE

## Indexes

- `(user_id, label) UNIQUE`

## RLS posture

Per-user; enforced in app.

## Governing decisions

- (none recorded yet)

## Related

- [Browser Tests API](../../api/browser-tests.md)

[mig]: ../../../src/neura/db/migrations/versions/002_browser_testing.py (+ 004 user_id FK)

