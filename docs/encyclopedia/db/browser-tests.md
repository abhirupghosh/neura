---
doc_id: encyclopedia.db.browser-tests
title: '`browser_tests` Table'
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
human_summary: Browser-test definitions — name, target URL, steps JSON, env vars,
  optional credential.
machine_summary: Migration 002_browser_testing.py creates browser_tests; updated in
  004 to FK user_id; rows drive /api/browser-tests definition CRUD.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- browser-testing
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.browser-test-credentials
  - encyclopedia.db.browser-test-runs
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/browser-tests.md
  html: docs/encyclopedia/db/browser-tests.html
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

# `browser_tests` table

> **Companion HTML:** [browser_tests.html](browser_tests.html)

Definitions for automated browser tests. Steps are a JSON list of actions (navigate, click, type, assert). `credential_id` optionally selects stored credentials to inject at run time.

## Source of truth

- Migration: [`002_browser_testing.py (+ 004 user_id FK)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id` | FK -> users.id |
| `name / target_url` | STRING |
| `steps` | JSONB — list of actions |
| `env / credential_id` | JSONB / FK NULLABLE |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id`
- `credential_id` -> `browser_test_credentials.id` NULLABLE

## Indexes

- `per migration`

## RLS posture

Per-user; enforced in app.

## Governing decisions

- (none recorded yet)

## Related

- [Browser Tests API](../../api/browser-tests.md)

[mig]: ../../../src/neura/db/migrations/versions/002_browser_testing.py (+ 004 user_id FK)

