---
doc_id: encyclopedia.db.agent-actions
title: '`agent_actions` Table'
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
human_summary: Append-only record of tool calls and agent decisions during a session.
machine_summary: Migration 001 creates agent_actions; rows produced by the tool executor
  and SDK event stream.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- agents
- observability
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.agent-sessions
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/agent-actions.md
  html: docs/encyclopedia/db/agent-actions.html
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

# `agent_actions` table

> **Companion HTML:** [agent_actions.html](agent_actions.html)

Append-only audit trail of agent actions: tool calls, file edits, sub-agent dispatches. Powers replay + post-run analysis.

## Source of truth

- Migration: [`001_initial_schema.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `session_id` | FK -> agent_sessions.session_id |
| `kind` | STRING — tool_call | file_edit | sub_agent | … |
| `payload` | JSONB |
| `created_at` | DateTime NOT NULL |

## Foreign keys

- `session_id` -> `agent_sessions.session_id`

## Indexes

- `(session_id, created_at)`

## RLS posture

Inherits from agent_sessions.

## Governing decisions

- (none recorded yet)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py

