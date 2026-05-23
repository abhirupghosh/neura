---
doc_id: api.cli-sessions
title: CLI Sessions Router — /v1/cli-sessions
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: 'Reference for /api/v1/cli-sessions: create, list, fetch, stop, delete
  CLI-backed coding-agent sessions; SSE stream of progress events.'
machine_summary: FastAPI router at /api/v1/cli-sessions; bearer auth; spawns AgentOrchestrator-managed
  CLI sessions (Claude CLI, Codex CLI); streams session events over SSE; persists
  session metadata in agent_sessions.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- agents
- cli
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.agent-sessions
  - reference.agents.session-manager
  - reference.agents.claude-cli
  - reference.agents.codex
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.cli-coding-task
disclosure_group: reference
source_paths:
  md: docs/api/cli-sessions.md
  html: docs/api/cli-sessions.html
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

# CLI Sessions Router — /api/v1/cli-sessions

> **Companion HTML:** [cli-sessions.html](cli-sessions.html)

Lifecycle management for CLI-backed coding-agent sessions (Claude CLI, Codex CLI).
Sessions run out-of-process inside isolated git worktrees; this router persists
metadata in `agent_sessions` and streams progress over SSE.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/v1/cli-sessions` |
| Source | [`src/neura/server/api.py`][src] (CLI session block) |
| Auth | bearer |
| Audience | engineer, agent |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/v1/cli-sessions/` | bearer | [`create_cli_session`][r1] |
| `GET` | `/api/v1/cli-sessions/` | bearer | [`list_cli_sessions`][r2] |
| `GET` | `/api/v1/cli-sessions/{session_id}` | bearer | [`get_cli_session`][r3] |
| `POST` | `/api/v1/cli-sessions/{session_id}/resume` | bearer | [`resume_cli_session`][r4] |
| `POST` | `/api/v1/cli-sessions/{session_id}/stop` | bearer | [`stop_cli_session`][r5] |
| `DELETE` | `/api/v1/cli-sessions/{session_id}` | bearer | [`delete_cli_session`][r6] |
| `GET` | `/api/v1/cli-sessions/{session_id}/stream` | bearer | [`stream_cli_session`][r7] |

## Schemas

- `CLISessionCreateRequest` — `tool` (`claude_cli` / `codex_cli`), `name`, `base_branch`, `prompt`.
- `CLISessionResponse` — full session metadata: branch, worktree path, status, exit code, total cost, duration.
- `CLISessionListResponse` — paginated list.

## Failure modes

- `401` — bearer missing.
- `404` — session not visible.
- `409` — stop called on already-finished session.
- `503` — `AgentOrchestrator` unavailable (`_get_orchestrator`).

## Backing

- `agent_sessions` — persistent session metadata.
- `AgentOrchestrator` — subprocess manager; see [`reference.agents.session-manager`](../reference/agents/session-manager.md).

[src]: ../../src/neura/server/api.py
[r1]: ../../src/neura/server/api.py#L1062
[r2]: ../../src/neura/server/api.py#L1084
[r3]: ../../src/neura/server/api.py#L1105
[r4]: ../../src/neura/server/api.py#L1122
[r5]: ../../src/neura/server/api.py#L1143
[r6]: ../../src/neura/server/api.py#L1153
[r7]: ../../src/neura/server/api.py#L1163

