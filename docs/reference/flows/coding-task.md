---
doc_id: reference.flows.coding-task
title: Coding Task Flow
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
human_summary: CodingTaskFlow — end-to-end pipeline from task trigger to PR creation.
  Loads project context, picks an agent backend (Claude SDK), runs the session, writes
  the run journal, and pushes the resulting branch.
machine_summary: CodingTaskFlow in src/neura/flows/coding_task.py; triggered on coding-task
  events; calls load_project_context, GatedToolExecutor with ProjectToolGate, persists
  memory via update_issue_scratchpad + write_run_journal.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
- agents
- github-integration
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.agent-sessions
  - encyclopedia.db.tasks
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.cli-coding-task
  - reference.flows.review-response
  - reference.flows.pr-comment-reviewer
  - reference.memory
disclosure_group: reference
source_paths:
  md: docs/reference/flows/coding-task.md
  html: docs/reference/flows/coding-task.html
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

# Coding Task Flow

> **Companion HTML:** [coding_task.html](coding_task.html)

`CodingTaskFlow` lives in [`src/neura/flows/coding_task.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

A coding-task event (e.g. a Linear issue assignment, a Slack `/neura code …` slash command, or an orchestrator-driven task) routed by `webhook_fanout` into this flow.

## Inputs

`NormalizedEvent` carrying repo, branch, issue ID, prompt, and optional project_id.

## Steps

1. Load `ProjectContext` via `load_project_context` (project metadata, integrations, memory roots).
2. Resolve agent backend (Claude SDK by default).
3. Set up a `GatedToolExecutor` with `ProjectToolGate` to enforce per-project tool allowlists.
4. Load scoped memory via `load_memory` (user/project/repo).
5. Run the agent session against an isolated worktree.
6. Stream tool calls + tokens to Langfuse; persist `conversation_messages` + `llm_usage_events`.
7. Write `update_issue_scratchpad` + `write_run_journal` for memory writeback.
8. Push the branch + open the PR via the GitHub App client.
9. Return `FlowResult` with `success`, `summary`, and `outputs.pr_url`.

## Outputs

`FlowResult` with `outputs.pr_url`, `outputs.branch`, `outputs.agent_session_id`. Persisted rows: agent_sessions, conversation_messages, llm_usage_events, memories.

## Failure modes

- Project context load fails (project deleted / no membership) — returns `FlowResult(success=False)`.
- Agent session fails — partial conversation + run journal still written.
- GitHub push fails — PR creation aborts but session metadata is preserved.
- Tool budget exceeded — `GatedToolExecutor` raises `BudgetExceeded`.

## Related

- [CLI coding task flow](cli-coding-task.md)
- [Review response flow](review-response.md)
- [Memory reference](../memory.md)

[src]: ../../../src/neura/flows/coding_task.py

