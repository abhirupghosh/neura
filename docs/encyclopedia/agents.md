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
last_updated: '2026-11-16'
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
  - decisions.0029-vercel-ai-gateway-gpt6
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.agent-backends
  - encyclopedia.tools-and-skills
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/agents.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-16'
  author: cursor
  change_type: updated
  summary: Model catalog now lists the interactive gateway ids in CHAT_MODELS. Sol stays the default, Luna stays background, and Fable models stay excluded.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Added LLM gateway, model catalog and reasoning-effort terms; removed the OpenRouter proxy (ADR-0029).
  content_changed: true
  reviewers: []
  related_pr: null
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

Domain glossary for the agent subsystem. Code lives in
[`src/neura/agents/`][agents] and [`src/neura/llm/`][llm]. Governed by
[ADR-0029][adr29] (which superseded [ADR-0002][adr2]). For the
architecture, see [`architecture/agent-backends.md`](../architecture/agent-backends.md).

## Agent backend

Historical term. Neura once ran four backends (Claude Agent SDK, Claude
CLI, Codex, OpenRouter) per [ADR-0002][adr2]; all were removed. Today every
LLM call is a chat completion through the [LLM gateway](#llm-gateway), and
background coding runs in the Modal sandbox harness.

## LLM gateway

The Vercel AI Gateway's OpenAI-compatible API at
`https://ai-gateway.vercel.sh/v1`, reached through
`gateway_client()` in [`llm/gateway.py`][gateway] with
`AI_GATEWAY_API_KEY`. Chat, Slack answers, titles, to-do capture and sales
extraction all use it. See
[`reference/agents/llm-gateway.md`](../reference/agents/llm-gateway.md).

## Model catalog

The only models Neura sends are the gateway ids in [`llm/models.py`][models]
`CHAT_MODELS`. **GPT-6.1 Sol** (`openai/gpt-6.1-sol`) is the interactive chat
and Slack default. **GPT-6 Luna** (`openai/gpt-6-luna`) is background work
(titles, to-do capture, sales extraction, automations). The same catalog also
offers Astra, GPT-6.1 Terra, the Gemini 4 suite, Claude Sonnet 5.5, Opus 5.5,
and Haiku 5.5, plus a current open-weight set (DeepSeek, Qwen, Llama, Kimi,
GLM, Mistral, GPT OSS). Claude Fable models are excluded. The chat and
automations APIs reject other ids; stored choices naming a retired model fall
back to the default when read.

## Reasoning effort

The picker's `low` / `medium` / `high` setting, saved per user and per
model in `users.model_reasoning_prefs` and sent as the standard
`reasoning_effort` field.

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
system prompt + memory + tools, streams gateway completions through
[`gateway_chat.py`][gateway_chat] via SSE, runs the tool loop, records
usage and cost, persists the response.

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

## Failure modes

- **Claude CLI run as root.** Refuses `--dangerously-skip-permissions`;
  container drops privileges via gosu.
- **Definition references unknown MCP server.** Registry load raises
  immediately — preferable to a runtime tool-call failure.
- **Retired model id in a request.** The chat API answers 422; a stored
  retired id silently falls back to the catalog default.

## References

- Architecture: [`../architecture/agent-backends.md`](../architecture/agent-backends.md)
- Tools + skills: [`tools-and-skills.md`](tools-and-skills.md)
- ADR-0029: [`../decisions/0029-vercel-ai-gateway-gpt6.md`](../decisions/0029-vercel-ai-gateway-gpt6.md)
- ADR-0002 (superseded): [`../decisions/0002-agent-backend-choice.md`](../decisions/0002-agent-backend-choice.md)

[agents]: ../../src/neura/agents/
[schema]: ../../src/neura/agents/schema.py
[registry]: ../../src/neura/agents/registry.py
[chat_agent]: ../../src/neura/agents/chat_agent.py
[prompt]: ../../src/neura/agents/prompt_assembler.py
[session]: ../../src/neura/agents/session_manager.py
[gateway_chat]: ../../src/neura/agents/gateway_chat.py
[llm]: ../../src/neura/llm/
[gateway]: ../../src/neura/llm/gateway.py
[models]: ../../src/neura/llm/models.py
[adr29]: ../decisions/0029-vercel-ai-gateway-gpt6.md
[adr2]: ../decisions/0002-agent-backend-choice.md
