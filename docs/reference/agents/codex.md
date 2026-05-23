---
doc_id: reference.agents.codex
title: Codex Agent Backend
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
human_summary: Codex backend — runs OpenAI Codex via the `codex app-server` subprocess.
  ChatGPT-subscription or API-key modes.
machine_summary: CodexAppServerAgent in src/neura/agents/codex_app_server.py; spawns
  `codex app-server` and talks JSON-RPC; consumed by cli-coding-task when tool=codex_cli.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- codex
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.claude-cli
  - reference.flows.cli-coding-task
  - api.codex-oauth
  - reference.mcp.consumed-codex
disclosure_group: reference
source_paths:
  md: docs/reference/agents/codex.md
  html: docs/reference/agents/codex.html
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

# Codex Backend

> **Companion HTML:** [codex.html](codex.html)

`CodexAppServerAgent` in [`src/neura/agents/codex_app_server.py`][src] drives the
OpenAI `codex app-server` subprocess.

## Class

```python
class CodexAppServerAgent(AgentBackend):
    async def run(self, prompt, *, working_dir, ...): ...
```

## Behavior

- Spawns `codex app-server` (see [`mcp_servers/codex.yaml`](../../../mcp_servers/codex.yaml)).
- Speaks JSON-RPC over stdio.
- `_extract_output` normalizes the response body across Codex protocol versions.
- Supports both API-key mode (env `CODEX_API_KEY`) and ChatGPT-subscription mode
  (per-user bearer + refresh — see [`/api/codex`](../../api/codex-oauth.md)).

## When to use

- A user prefers Codex's planning style or has a Codex subscription.
- The session is dispatched via [cli-coding-task](../flows/cli-coding-task.md) with `tool=codex_cli`.

## Failure modes

- `codex` not installed / wrong protocol version — spawn fails or RPC errors.
- ChatGPT-subscription refresh expired — backend prompts a re-auth via `/api/codex/refresh`.
- Subprocess crash — session marked `failed`.

## Governing decisions

- [ADR-0002](../../decisions/0002-agent-backend-choice.md)

## Related

- [Codex MCP](../mcp/consumed-codex.md)
- [Codex OAuth API](../../api/codex-oauth.md)

[src]: ../../../src/neura/agents/codex_app_server.py

