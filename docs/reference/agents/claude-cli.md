---
doc_id: reference.agents.claude-cli
title: Claude CLI Agent Backend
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
human_summary: Claude CLI backend — drives the `claude` CLI binary as a subprocess.
  Used when isolation or external tooling are preferred over in-process SDK calls.
machine_summary: ClaudeCLIAgent in src/neura/agents/claude_cli.py; implements AgentBackend
  by spawning a subprocess; consumed by the cli-coding-task flow and /api/v1/cli-sessions.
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
  depends_on: []
  governed_by:
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.claude-sdk
  - reference.agents.session-manager
  - reference.flows.cli-coding-task
disclosure_group: reference
source_paths:
  md: docs/reference/agents/claude-cli.md
  html: docs/reference/agents/claude-cli.html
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

# Claude CLI Backend

> **Companion HTML:** [claude-cli.html](claude-cli.html)

`ClaudeCLIAgent` in [`src/neura/agents/claude_cli.py`][src] drives the `claude` CLI
as a subprocess. State lives in the child process; neura streams stdout/stderr.

## Class

```python
class ClaudeCLIAgent(AgentBackend):
    async def run(self, prompt, *, working_dir, ...): ...
```

## Behavior

- Spawns `claude` with the configured stream-json output mode.
- Reads NDJSON events from stdout — `text`, `tool_use`, `tool_result`, `completion`.
- Forwards events to the session manager (Redis pub/sub + SSE consumers).
- On exit, captures exit_code, total_cost, duration from the final summary event.

## When to use

- Per-session isolation (worktrees, env vars).
- Long-running sessions that survive Python-process restarts.
- The [cli-coding-task flow](../flows/cli-coding-task.md) and the
  [`/api/v1/cli-sessions`](../../api/cli-sessions.md) surface.

## Failure modes

- `claude` not on `PATH` — subprocess spawn raises.
- Subprocess crash mid-run — session_manager marks the session `failed` with
  the partial output preserved.
- Tool calls without a backing implementation — Claude returns a tool error;
  the agent typically self-corrects.

## Governing decisions

- [ADR-0002](../../decisions/0002-agent-backend-choice.md)

## Related

- [Codex backend](codex.md)
- [Session manager](session-manager.md)
- [CLI Sessions API](../../api/cli-sessions.md)

[src]: ../../../src/neura/agents/claude_cli.py

