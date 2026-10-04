---
doc_id: reference.agents.registry
title: Agent Registry
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent registry — maps backend names (`claude_sdk`, `claude_cli`, `codex_cli`,
  …) to their implementing class. Called by flows + session manager.
machine_summary: AgentRegistry in src/neura/agents/registry.py; resolves backend name
  -> AgentBackend implementation; registered at startup by agent module __init__.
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
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.claude-sdk
  - reference.agents.claude-cli
  - reference.agents.codex
  - reference.agents.session-manager
disclosure_group: reference
source_paths:
  md: docs/reference/agents/registry.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Pointer to the OpenRouter proxy replaced by the LLM gateway reference.
  content_changed: true
  reviewers: []
  related_pr: null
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

# Agent Registry

`AgentRegistry` in [`src/neura/agents/registry.py`][src] dispatches backend names
to their implementing class. Flows and the session manager call into the
registry; backends register themselves at module-import time.

## Class

```python
class AgentRegistry:
    def register(self, name: str, factory: Callable[..., AgentBackend]) -> None: ...
    def get(self, name: str) -> AgentBackend: ...
```

## Registered backends

| Name | Class | Source |
|---|---|---|
| `claude_sdk` | `ClaudeAgentSDKBackend` | [claude_agent_sdk_backend.py](../../../src/neura/agents/claude_agent_sdk_backend.py) |
| `claude_cli` | `ClaudeCLIAgent` | [claude_cli.py](../../../src/neura/agents/claude_cli.py) |
| `codex_cli` | `CodexAppServerAgent` | [codex_app_server.py](../../../src/neura/agents/codex_app_server.py) |

Chat completions are not a backend in the registry sense — `ChatAgent` calls the
Vercel AI Gateway directly. See [llm-gateway.md](llm-gateway.md).

## Failure modes

- Unknown backend name — `KeyError` from `.get()`.
- Backend factory raises during construction — flows fall back to the default backend.

## Related

- [Session manager](session-manager.md)
- [Coding task flow](../flows/coding-task.md)

[src]: ../../../src/neura/agents/registry.py

