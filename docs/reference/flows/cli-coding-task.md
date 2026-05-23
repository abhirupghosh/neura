---
doc_id: reference.flows.cli-coding-task
title: CLI Coding Task Flow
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
human_summary: CLICodingTaskFlow — Slack mention or admin trigger spawns a CLI agent
  (Claude CLI or Codex CLI) in a worktree, streams progress, opens a PR.
machine_summary: CLICodingTaskFlow in src/neura/flows/cli_coding_task.py; uses AgentOrchestrator
  to spawn CLI subprocess; streams via SSE/Redis; PR creation on session success.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
- agents
- cli
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.agent-sessions
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.coding-task
  - reference.agents.claude-cli
  - reference.agents.codex
  - api.cli-sessions
disclosure_group: reference
source_paths:
  md: docs/reference/flows/cli-coding-task.md
  html: docs/reference/flows/cli-coding-task.html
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

# CLI Coding Task Flow

> **Companion HTML:** [cli_coding_task.html](cli_coding_task.html)

`CLICodingTaskFlow` lives in [`src/neura/flows/cli_coding_task.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

Slack mention containing a CLI keyword, or an admin/orchestrator trigger that explicitly selects a CLI backend (Claude CLI or Codex CLI).

## Inputs

`NormalizedEvent` carrying repo, branch, prompt, and the CLI tool selector.

## Steps

1. Resolve repo + branch + prompt from the event.
2. Spawn an isolated git worktree via `WorktreeManager`.
3. Hand off to `AgentOrchestrator.create_session(tool=...)` which forks the CLI subprocess.
4. Stream stdout/stderr through the session manager → Redis → SSE clients.
5. On session exit, evaluate exit_code + total_cost + duration; persist into `agent_sessions`.
6. On success, push the branch and open the PR.
7. Return `FlowResult` summarizing the run.

## Outputs

`FlowResult` with `outputs.session_id`, `outputs.pr_url` (on success). Persisted rows: agent_sessions, agent_actions.

## Failure modes

- CLI not installed / not on PATH — session creation raises and flow returns failure.
- Worktree creation fails (dirty parent repo, missing branch) — flow aborts.
- Session times out — orchestrator kills the subprocess, flow records exit_code = 124.
- PR open fails — session metadata preserved, flow returns partial success.

## Related

- [Coding task flow](coding-task.md)
- [Claude CLI backend](../agents/claude-cli.md)
- [Codex backend](../agents/codex.md)
- [CLI Sessions API](../../api/cli-sessions.md)

[src]: ../../../src/neura/flows/cli_coding_task.py

