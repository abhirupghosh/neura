---
doc_id: encyclopedia.db.meeting-brief-deliveries
title: '`meeting_brief_deliveries` Table'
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
human_summary: Per-meeting brief delivery rows — when a brief was sent to which user/channel
  and whether it succeeded.
machine_summary: Migration 030 creates meeting_brief_deliveries; one row per delivery;
  idempotency_key prevents duplicate sends.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- meetings
- observability
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.meeting-user-preferences
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/meeting-brief-deliveries.md
  html: docs/encyclopedia/db/meeting-brief-deliveries.html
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

# `meeting_brief_deliveries` table

> **Companion HTML:** [meeting_brief_deliveries.html](meeting_brief_deliveries.html)

Delivery log for meeting briefs. `idempotency_key` (e.g. (meeting_id, user_id)) prevents re-sends on retry.

## Source of truth

- Migration: [`030_meeting_user_preferences.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id / meeting_id` | STRING NOT NULL |
| `channel` | STRING — slack | email |
| `status / error` | STRING / TEXT NULLABLE |
| `idempotency_key` | STRING UNIQUE |
| `created_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id`

## Indexes

- `UNIQUE (idempotency_key)`

## RLS posture

Per-user.

## Governing decisions

- (none recorded yet)

[mig]: ../../../src/neura/db/migrations/versions/030_meeting_user_preferences.py

