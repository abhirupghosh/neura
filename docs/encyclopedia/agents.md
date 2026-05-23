---
doc_id: encyclopedia.agents
title: "Agents — Glossary"
section: encyclopedia
type: concept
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
human_summary: "Domain glossary for the agent surface — backends, registry, slots, identities, chat vs coding agents, prompt assembler."
machine_summary: "Defines agent backend, AgentDefinition, AgentRegistry, slot, agent_id, identity, system prompt assembler, chat agent, coding agent for the Neura agent subsystem."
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
  - architecture.agent-backends
  - encyclopedia.tools-and-skills
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/agents.md
  html: docs/encyclopedia/agents.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content during Phase 2 PR3 of the docs overhaul (project 012).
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

# Agents — Glossary

> **Companion HTML:** [agents.html](agents.html)

Domain glossary for the agent subsystem. Code lives in
[`src/neura/agents/`][agents]. Governed by [ADR-0002][adr2]. For the
architecture, see [`architecture/agent-backends.md`](../architecture/agent-backends.md).

## Agent backend

A concrete `AgentBackend` ABC implementation that knows how to `run` a
prompt. Four backends ship: `ClaudeAgentSDKBackend` (in-process Anthropic
SDK), `ClaudeCLIBackend` (`claude -p` subprocess), `CodexBackend`
(`codex exec` subprocess), and `OpenRouterChat` (HTTPX to OpenRouter).
Code: [`base.py`][base], [`claude_agent_sdk_backend.py`][sdk],
[`claude_cli.py`][cli], [`providers/codex_provider.py`][codex].

## Agent definition

The YAML-backed [`AgentDefinition`][schema] dataclass that names a
backend (`claude_agent_sdk` / `claude_cli` / `codex` / `openrouter`), a
`model`, a `system_prompt`, a tool list, and an `mcp_servers` list. One
YAML file in `agents/` per definition.

## Agent registry

Process-wide singleton [`AgentRegistry`][registry] holding
`{name → AgentDefinition}`. Populated by `load_from_directory(path)` at
app startup. `get(name)` is the standard read; `clear()` and `reset()`
are test-only.

## Agent slot

A persisted association between a user and an agent name, stored on
`users.slot` (default `"default"`). Lets the chat path pick the same
agent every time without re-specifying. The seed `agent@abhirupghosh.com`
user has slot `default`.

## Agent identity / agent_id

The opaque string the agent uses to identify itself when writing to
shared stores (PR-evidence, agent-memory). Convention: per-agent slug
like `pepper`, `codex-e2e`, `default`. Distinct from `user_id` — the
user owns the bearer, the agent identifies its work.

## Chat agent

The user-facing orchestrator in [`chat_agent.py`][chat_agent]. Composes
system prompt + memory + tools, calls the selected backend, streams
tokens via SSE, persists the response.

## Coding agent

A pattern (not a class) where a flow dispatches a Claude or Codex
backend with a coding-focused system prompt, MCP tools for GitHub /
Linear / Greptile, and a working directory under `WORK_DIR`. See
`CodingTaskFlow` and `CLICodingTaskFlow`.

## System prompt assembler

[`prompt_assembler.py`][prompt] — composes the final system prompt from
`AgentDefinition.system_prompt` + memory summaries + project context +
tool-use guidance. Handles template variables (`{{user_name}}`,
`{{project_slug}}`).

## Session manager

[`session_manager.py`][session] — tracks the PIDs of in-flight
subprocess backends so callers can cancel an in-progress flow via
`terminate()`. Not used for in-process backends.

## OpenRouter proxy

A localhost HTTP server [`openrouter_proxy.py`][or_proxy] that exposes
an Anthropic-shaped completions endpoint backed by OpenRouter. Lets the
Claude Agent SDK route non-Anthropic models through OpenRouter while
still using its native tool-use loop. Started once per process; shut
down via `ClaudeAgentSDKBackend.shutdown_proxy()`.

## Failure modes

- **Claude CLI run as root.** Refuses `--dangerously-skip-permissions`;
  container drops privileges via gosu.
- **Definition references unknown MCP server.** Registry load raises
  immediately — preferable to a runtime tool-call failure.
- **Two SDK backends fight for the proxy port.** Process-wide singleton
  prevents this within one container; multi-worker deployments require
  per-process proxies.

## References

- Architecture: [`../architecture/agent-backends.md`](../architecture/agent-backends.md)
- Tools + skills: [`tools-and-skills.md`](tools-and-skills.md)
- ADR-0002: [`../decisions/0002-agent-backend-choice.md`](../decisions/0002-agent-backend-choice.md)

[agents]: ../../src/neura/agents/
[base]: ../../src/neura/agents/base.py
[sdk]: ../../src/neura/agents/claude_agent_sdk_backend.py
[cli]: ../../src/neura/agents/claude_cli.py
[codex]: ../../src/neura/agents/providers/codex_provider.py
[schema]: ../../src/neura/agents/schema.py
[registry]: ../../src/neura/agents/registry.py
[chat_agent]: ../../src/neura/agents/chat_agent.py
[prompt]: ../../src/neura/agents/prompt_assembler.py
[session]: ../../src/neura/agents/session_manager.py
[or_proxy]: ../../src/neura/agents/openrouter_proxy.py
[adr2]: ../decisions/0002-agent-backend-choice.md
