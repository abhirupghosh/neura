---
doc_id: encyclopedia.db.conversation-message-feedback
title: '`conversation_message_feedback` Table'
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
human_summary: Per-message up/down feedback rows with optional comment. Created via
  POST /api/chats/{id}/feedback.
machine_summary: Migration 034 creates conversation_message_feedback; one row per
  (message_id, user_id); rating enum (up|down); used for offline eval and Langfuse
  score sync.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- chat
- observability
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.conversation-messages
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/conversation-message-feedback.md
  html: docs/encyclopedia/db/conversation-message-feedback.html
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

# `conversation_message_feedback` table

> **Companion HTML:** [conversation_message_feedback.html](conversation_message_feedback.html)

Per-message feedback. Captures up/down rating + optional comment; one row per (message_id, user_id). Synced to Langfuse as a score for offline eval.

## Source of truth

- Migration: [`034_conversation_message_feedback.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `message_id` | FK -> conversation_messages.id ON DELETE CASCADE |
| `user_id` | FK -> users.id |
| `rating` | STRING — up | down |
| `comment` | TEXT NULLABLE |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `message_id` -> `conversation_messages.id` ON DELETE CASCADE
- `user_id` -> `users.id`

## Indexes

- `UNIQUE (message_id, user_id)`

## RLS posture

Inherits from conversations.

## Governing decisions

- [ADR-0007](../../decisions/adr-0007.md)

[mig]: ../../../src/neura/db/migrations/versions/034_conversation_message_feedback.py

