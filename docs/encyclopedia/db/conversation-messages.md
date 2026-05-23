---
doc_id: encyclopedia.db.conversation-messages
title: '`conversation_messages` Table'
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
human_summary: 'Append-only messages within a conversation: user/assistant/tool/system
  role rows with content, tool_calls, attachments, and Langfuse trace IDs.'
machine_summary: Migration 022 creates conversation_messages; FK to conversations.id;
  migration 033 adds langfuse_trace_id and langfuse_span_id columns per ADR-0007.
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
  depends_on:
  - encyclopedia.db.conversations
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.conversation-message-feedback
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/conversation-messages.md
  html: docs/encyclopedia/db/conversation-messages.html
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

# `conversation_messages` table

> **Companion HTML:** [conversation_messages.html](conversation_messages.html)

Append-only messages. Each row holds the message role, content, tool_calls (JSON list), attachments (JSON list), and Langfuse trace/span IDs for cross-system tracing.

## Source of truth

- Migration: [`022_conversations_messages.py (+ 033 for Langfuse IDs)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `conversation_id` | FK -> conversations.id ON DELETE CASCADE |
| `role` | STRING — user | assistant | system | tool |
| `content` | TEXT |
| `tool_calls / attachments` | JSONB |
| `langfuse_trace_id / langfuse_span_id` | STRING NULLABLE — added in 033 |
| `created_at` | DateTime NOT NULL |

## Foreign keys

- `conversation_id` -> `conversations.id` ON DELETE CASCADE

## Indexes

- `(conversation_id, created_at)`

## RLS posture

Inherits from conversations.

## Governing decisions

- [ADR-0007](../../decisions/adr-0007.md)

## Related

- [Chats API](../../api/chats.md)
- [conversation_message_feedback](conversation-message-feedback.md)

[mig]: ../../../src/neura/db/migrations/versions/022_conversations_messages.py (+ 033 for Langfuse IDs)

