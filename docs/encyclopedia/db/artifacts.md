---
doc_id: encyclopedia.db.artifacts
title: '`artifacts` Table'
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
human_summary: Chat-scoped artifacts (canvases, code blocks, files) emitted by agents
  during a conversation.
machine_summary: Migration 025 creates artifacts; FK to conversations.id; kind/title/content/metadata
  fields persisted alongside owning conversation.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- artifacts
- chat
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.conversations
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/artifacts.md
  html: docs/encyclopedia/db/artifacts.html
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

# `artifacts` table

> **Companion HTML:** [artifacts.html](artifacts.html)

Durable outputs from agents. Tied to a conversation; soft delete via the API.

## Source of truth

- Migration: [`025_artifacts.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `conversation_id` | FK -> conversations.id ON DELETE CASCADE |
| `kind` | STRING — canvas | code | file_ref | … |
| `title` | STRING |
| `content` | TEXT |
| `metadata` | JSONB |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- `conversation_id` -> `conversations.id` ON DELETE CASCADE

## Indexes

- `(conversation_id, created_at)`

## RLS posture

Inherits from conversations.

## Governing decisions

- (none recorded yet)

## Related

- [Artifacts API](../../api/artifacts.md)

[mig]: ../../../src/neura/db/migrations/versions/025_artifacts.py

