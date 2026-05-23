---
doc_id: encyclopedia.db.conversations
title: '`conversations` Table'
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
human_summary: Top-level chat sessions. One row per conversation between a user and
  an agent in the context of a project.
machine_summary: Migration 022_conversations_messages.py creates conversations; FKs
  to users.id + projects.id; timestamps drive sort order.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- chat
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.conversation-messages
  - encyclopedia.db.artifacts
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/conversations.md
  html: docs/encyclopedia/db/conversations.html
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

# `conversations` table

> **Companion HTML:** [conversations.html](conversations.html)

One row per chat session. A conversation lives inside a project; the title + last_message_at are denormalized for cheap list views.

## Source of truth

- Migration: [`022_conversations_messages.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id` | FK -> users.id |
| `project_id` | FK -> projects.id NULLABLE |
| `title` | STRING — user-editable label |
| `created_at / updated_at / last_message_at` | DateTime NOT NULL |

## Foreign keys

- `user_id` -> `users.id`
- `project_id` -> `projects.id` ON DELETE SET NULL

## Indexes

- `per-user listing index`

## RLS posture

Visibility scoped via user_id + project membership.

## Governing decisions

- (none recorded yet)

## Related

- [Chats API](../../api/chats.md)

[mig]: ../../../src/neura/db/migrations/versions/022_conversations_messages.py

