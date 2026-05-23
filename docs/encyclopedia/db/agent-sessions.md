---
doc_id: encyclopedia.db.agent-sessions
title: '`agent_sessions` Table'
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
human_summary: Coding-agent session records — one row per Claude SDK / Claude CLI
  / Codex CLI run.
machine_summary: Migration 001_initial_schema.py creates agent_sessions; migration
  003 adds CLI/orchestrator fields (worktree_path, base_branch, base_commit, exit_code).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.agent-actions
  - encyclopedia.db.tasks
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/agent-sessions.md
  html: docs/encyclopedia/db/agent-sessions.html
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

# `agent_sessions` table

> **Companion HTML:** [agent_sessions.html](agent_sessions.html)

Per-run session metadata. Tracks tool/backend, branch/worktree, start/end timestamps, cost, exit code. Drives `/api/v1/cli-sessions` and session resume.

## Source of truth

- Migration: [`001_initial_schema.py (+ 003 CLI fields)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `session_id` | UUID PK |
| `tool` | STRING — claude_sdk | claude_cli | codex_cli |
| `name` | STRING — user-facing label |
| `status` | STRING — running | succeeded | failed | cancelled |
| `branch / base_branch / base_commit` | STRING |
| `worktree_path` | STRING |
| `agent_session_id` | STRING — backend-side session ID |
| `exit_code / total_cost_usd / duration_ms` | INT / NUMERIC / INT |
| `created_at` | DateTime NOT NULL |

## Foreign keys

- per migration

## Indexes

- `(tool, created_at)`

## RLS posture

Per-user via metadata; enforced in app.

## Governing decisions

- (none recorded yet)

## Related

- [CLI Sessions API](../../api/cli-sessions.md)
- [Session manager](../../reference/agents/session-manager.md)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py (+ 003 CLI fields)

