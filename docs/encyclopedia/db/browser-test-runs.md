---
doc_id: encyclopedia.db.browser-test-runs
title: '`browser_test_runs` Table'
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
human_summary: Run history rows for browser tests — status, started/finished, artifacts
  (screenshots, video path), error.
machine_summary: Migration 002 creates browser_test_runs; FK to browser_tests.id;
  status enum tracks lifecycle; artifact paths validated by _validate_artifact_path.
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
  depends_on:
  - encyclopedia.db.browser-tests
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/browser-test-runs.md
  html: docs/encyclopedia/db/browser-test-runs.html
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

# `browser_test_runs` table

> **Companion HTML:** [browser_test_runs.html](browser_test_runs.html)

One row per run. Status tracks lifecycle (pending → running → finished/cancelled/failed). `artifacts` JSON holds video + screenshot paths inside the per-run directory.

## Source of truth

- Migration: [`002_browser_testing.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `run_id` | UUID PK |
| `test_id` | FK -> browser_tests.id ON DELETE CASCADE |
| `status` | STRING — pending | running | finished | failed | cancelled |
| `started_at / finished_at` | DateTime NULLABLE |
| `artifacts / error` | JSONB / TEXT NULLABLE |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `test_id` -> `browser_tests.id` ON DELETE CASCADE

## Indexes

- `(test_id, created_at)`

## RLS posture

Inherits from browser_tests.

## Governing decisions

- (none recorded yet)

## Related

- [Browser Tests API](../../api/browser-tests.md)

[mig]: ../../../src/neura/db/migrations/versions/002_browser_testing.py

