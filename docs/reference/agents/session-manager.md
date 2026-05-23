---
doc_id: reference.agents.session-manager
title: Agent Session Manager
section: reference
type: module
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
human_summary: 'Session manager — long-running CLI agent sessions: spawn, stream,
  persist, resume, stop.'
machine_summary: SessionManager in src/neura/agents/session_manager.py; coordinates
  subprocess lifecycle for CLI backends; persists state in agent_sessions; streams
  events via Redis/SSE.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- cli
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.agent-sessions
  - encyclopedia.db.agent-actions
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.claude-cli
  - reference.agents.codex
  - api.cli-sessions
disclosure_group: reference
source_paths:
  md: docs/reference/agents/session-manager.md
  html: docs/reference/agents/session-manager.html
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

# Session Manager

> **Companion HTML:** [session-manager.html](session-manager.html)

`SessionManager` in [`src/neura/agents/session_manager.py`][src] coordinates the
lifecycle of long-running CLI-backend sessions (Claude CLI, Codex CLI). State
lives in `agent_sessions`; live events flow over Redis pub/sub + SSE.

## Class

```python
class SessionManager:
    async def create(self, request: CLISessionCreateRequest) -> SessionMetadata: ...
    async def list(self) -> list[SessionMetadata]: ...
    async def get(self, session_id: str) -> SessionMetadata: ...
    async def stop(self, session_id: str) -> None: ...
    async def stream(self, session_id: str) -> AsyncIterator[Event]: ...
```

## Behavior

1. `create` — allocate session_id, persist `agent_sessions` row, create the
   worktree via `WorktreeManager`, spawn the backend subprocess.
2. While running — read NDJSON events from the subprocess, fan out to Redis,
   persist representative events into `agent_actions`.
3. On exit — capture exit_code, total_cost, duration; mark `agent_sessions` row.
4. `resume` (where the backend supports it) re-attaches to the persisted session ID.

## Failure modes

- Subprocess crash — session marked `failed` with last event preserved.
- Redis unavailable — events buffered in-memory; SSE consumers see a gap.
- Worktree creation fails — session creation aborts.

## Persisted rows

- `agent_sessions` — session metadata.
- `agent_actions` — append-only event audit trail.

## Related

- [CLI Sessions API](../../api/cli-sessions.md)
- [Claude CLI backend](claude-cli.md)
- [Codex backend](codex.md)

[src]: ../../../src/neura/agents/session_manager.py

