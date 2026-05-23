---
doc_id: reference.agents.claude-sdk
title: Claude SDK Agent Backend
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
human_summary: Claude SDK backend — runs Claude inside the same Python process via
  the `claude` SDK. Default backend for the coding-task flow.
machine_summary: ClaudeAgentSDKBackend in src/neura/agents/claude_agent_sdk_backend.py;
  implements AgentBackend; iterates the SDK's event stream (tool_use, tool_result,
  text); per ADR-0002.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.registry
  - reference.agents.claude-cli
disclosure_group: reference
source_paths:
  md: docs/reference/agents/claude-sdk.md
  html: docs/reference/agents/claude-sdk.html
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

# Claude SDK Backend

> **Companion HTML:** [claude-sdk.html](claude-sdk.html)

`ClaudeAgentSDKBackend` in [`src/neura/agents/claude_agent_sdk_backend.py`][src]
implements the `AgentBackend` interface using the `claude` Python SDK. Runs
in-process — no subprocess.

## Class

```python
class ClaudeAgentSDKBackend(AgentBackend):
    async def run(self, prompt, *, system, tools, ...): ...
```

## Behavior

1. Builds the SDK client with model + max_tokens + temperature from settings.
2. Streams the event sequence: `text_delta`, `tool_use`, `tool_result`, etc.
3. Uses `_summarize_input` to short-form tool input for logs.
4. Uses `_extract_text` and `_is_tool_result` to normalize SDK message variants.
5. Returns an `AgentResult` with `output`, `tool_calls`, `usage`, `messages`.

## When to use

Default for the [coding-task flow](../flows/coding-task.md). Strong when:

- The model needs to be hosted within neura's Python process (no separate CLI install).
- Tool calls are routed through the in-process tool executor + budget gate.
- Langfuse tracing is in-band.

## Failure modes

- SDK auth missing — raises on first call.
- Tool budget exceeded — `GatedToolExecutor` raises `BudgetExceeded`.
- Model context overflow — surfaces as an SDK error; the flow logs + retries with a truncated context.

## Governing decisions

- [ADR-0002 — Agent backend choice](../../decisions/0002-agent-backend-choice.md)

## Related

- [Claude CLI backend](claude-cli.md) — subprocess-based alternative.
- [Registry](registry.md) — backend dispatch.
- [Session manager](session-manager.md) — long-running session lifecycle.

[src]: ../../../src/neura/agents/claude_agent_sdk_backend.py

