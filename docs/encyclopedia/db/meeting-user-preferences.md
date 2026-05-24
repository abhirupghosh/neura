---
doc_id: encyclopedia.db.meeting-user-preferences
title: '`meeting_user_preferences` Table'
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
human_summary: Per-user meeting brief preferences (delivery channel, opt-in flags).
machine_summary: Migration 030 creates meeting_user_preferences; one row per user;
  consumed by the meeting brief delivery pipeline.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- meetings
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.users
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.meeting-brief-deliveries
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/meeting-user-preferences.md
  html: docs/encyclopedia/db/meeting-user-preferences.html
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

# `meeting_user_preferences` table

> **Companion HTML:** [meeting_user_preferences.html](meeting_user_preferences.html)

User-level preferences for the meeting briefs feature. Holds delivery channel choice (Slack DM, email), opt-in flags, content depth.

## Source of truth

- Migration: [`030_meeting_user_preferences.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id` | FK -> users.id |
| `channel / opt_in / depth` | STRING / BOOL / STRING |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id`

## Indexes

- `UNIQUE on `user_id``

## RLS posture

Per-user.

## Governing decisions

- (none recorded yet)

## Related

- [Admin Orchestration API (meeting routes)](../../api/admin-orchestration.md)

[mig]: ../../../src/neura/db/migrations/versions/030_meeting_user_preferences.py

