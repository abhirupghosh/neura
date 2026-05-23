---
doc_id: encyclopedia.db.llm-usage-events
title: '`llm_usage_events` Table'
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
human_summary: Per-call LLM usage events — model, prompt/completion tokens, cost,
  latency, Langfuse IDs.
machine_summary: Migration 026 creates llm_usage_events; one row per provider call;
  drives /api/chats/usage rollups and Langfuse cross-tracing.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- observability
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/llm-usage-events.md
  html: docs/encyclopedia/db/llm-usage-events.html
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

# `llm_usage_events` table

> **Companion HTML:** [llm_usage_events.html](llm_usage_events.html)

One row per LLM/provider call. Drives cost rollups, latency dashboards, and Langfuse cross-tracing.

## Source of truth

- Migration: [`026_llm_usage_events.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `user_id / project_id / conversation_id` | FKs NULLABLE |
| `model / provider` | STRING |
| `prompt_tokens / completion_tokens / total_cost_usd` | INT / INT / NUMERIC |
| `latency_ms` | INT |
| `langfuse_trace_id / langfuse_span_id` | STRING NULLABLE |
| `created_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `(user_id, created_at)`

## RLS posture

Per-user via metadata.

## Governing decisions

- [ADR-0007](../../decisions/adr-0007.md)

[mig]: ../../../src/neura/db/migrations/versions/026_llm_usage_events.py

