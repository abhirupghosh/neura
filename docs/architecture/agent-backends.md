---
doc_id: architecture.agent-backends
title: "Agent Backends — Architecture"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of the agent-backend abstraction — Claude SDK, Claude CLI, Codex, OpenRouter; selection, dispatch, lifecycle."
machine_summary: "Four agent backends behind AgentBackend ABC: ClaudeAgentSDKBackend (in-process), ClaudeCLIBackend (subprocess), CodexBackend (subprocess), OpenRouterChat (HTTP). Selection driven by AgentRegistry YAML + flow context. SDK backend launches OpenRouter proxy for non-Anthropic models."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- agents
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  governed_by:
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.flow-runner
  - architecture.mcp-transport
  - architecture.tool-budget
recommended_next_docs:
- architecture.flow-runner
- architecture.mcp-transport
- encyclopedia.agents
disclosure_group: reference
source_paths:
  md: docs/architecture/agent-backends.md
  html: docs/architecture/agent-backends.html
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
order: 3
summary: "Architecture of the agent-backend abstraction — Claude SDK, Claude CLI, Codex, OpenRouter."
---

# Agent Backends — Architecture

> **Companion HTML:** [agent-backends.html](agent-backends.html)

Per [ADR-0002][adr2], Neura supports four agent runtimes: the in-process
Claude Agent SDK, the Claude CLI subprocess, the Codex CLI subprocess,
and OpenRouter chat completions. All four sit behind a single
`AgentBackend` ABC and one shared `AgentRegistry` populated from YAML
definitions. Flows pick a backend per task; chat picks one per
conversation.

## Components

| Component | Source | Purpose |
|---|---|---|
| `AgentBackend` ABC | [`agents/base.py`][base] | Abstract `run(prompt, *, work_dir, env, ...) -> AgentResult`. |
| `AgentResult` | [`agents/base.py`][base] | `output: str`, `exit_code: int`, `duration_seconds`, `backend`, `error`. |
| `AgentDefinition` schema | [`agents/schema.py`][schema] | YAML-backed: `name`, `backend`, `system_prompt`, `tools`, `model`, `mcp_servers`. |
| `AgentRegistry` | [`agents/registry.py`][registry] | Singleton; `load_from_directory("agents/")` + `get(name)`. |
| `ClaudeAgentSDKBackend` | [`agents/claude_agent_sdk_backend.py`][sdk] | In-process Anthropic SDK call; spins an OpenRouter proxy when the agent's `model` is not an Anthropic model. |
| `ClaudeCLIBackend` | [`agents/claude_cli.py`][cli] | `claude --dangerously-skip-permissions -p <prompt>` subprocess (non-root user required). |
| `CodexBackend` | [`agents/providers/codex_provider.py`][codex] | `codex exec` subprocess + the `codex_app_server` long-running variant. |
| `OpenRouterChat` | [`agents/openrouter_chat.py`][or_chat] | HTTPX client; used directly by `ChatAgent` and indirectly by the SDK proxy. |
| `OpenRouterProxy` | [`agents/openrouter_proxy.py`][or_proxy] | Local HTTP server exposing Anthropic-shaped completions backed by OpenRouter; launched once per process. |
| `ChatAgent` | [`agents/chat_agent.py`][chat_agent] | User-facing chat orchestrator; assembles system prompt, loads tools, streams tokens. |
| `PromptAssembler` | [`agents/prompt_assembler.py`][prompt] | Composes system prompt from agent definition + memory + project context. |
| `SessionManager` | [`agents/session_manager.py`][session] | Tracks in-flight backend subprocesses for cancel/kill. |
| `output_parser` | [`agents/output_parser.py`][parser] | Parses Claude CLI / Codex stream-json output into intermediate events. |

## Data flow

```
                       AgentRegistry (singleton)
                              │ load_from_directory("agents/")
                              ▼
                       {name → AgentDefinition}
                              │
   Flow / ChatAgent ─── get(name) ───┐
                                     ▼
                          ┌──────────────────────┐
                          │ AgentDefinition.backend │
                          └──────────┬──────────────┘
                                     │
        ┌─────────────────┬──────────┼──────────┬─────────────────┐
        ▼                 ▼          ▼          ▼                 ▼
ClaudeAgentSDK     ClaudeCLI    Codex    OpenRouterChat   (cursor, browser_test)
   (in-process)     (subproc)  (subproc)  (HTTP)
        │
        │ if model is non-Anthropic
        ▼
OpenRouterProxy (localhost) ── HTTPX ──► api.openrouter.ai
```

## Lifecycle

1. **Registry load** — At app startup `bootstrap.create_app_context` calls
   `AgentRegistry().load_from_directory(settings.AGENT_DIR)` (defaults to
   `agents/`). YAML files in that directory become `AgentDefinition`s.
2. **Selection** — A flow calls `AgentRegistry().get("coding-task")`; the
   chat path resolves the agent slot from the conversation's `agent_slot`
   column.
3. **Backend dispatch** — `definition.backend` switches to the concrete
   implementation. The SDK backend additionally peeks at
   `definition.model`: Anthropic models go direct; everything else routes
   through the OpenRouter proxy, started lazily once per process and shut
   down via `ClaudeAgentSDKBackend.shutdown_proxy()` on app exit.
4. **Tool prep** — `tools.budget.ContextBudgetManager` enforces a
   per-session token ceiling (default 8192) on the loaded tool
   definitions, evicting LRU when overflowing. See
   [`tool-budget.md`](tool-budget.md).
5. **Run** — `backend.run(prompt, work_dir, env)` returns an `AgentResult`.
   Subprocess backends stream stdout into `output_parser.parse_stream` so
   tool calls surface as events.
6. **Trace** — Each call writes a Langfuse generation per
   [`observability.md`](observability.md); the trace ID is propagated via
   `Langfuse.set_session_id` for chat correlation.

## Failure modes

- **Claude CLI run as root → refuses.** The CLI rejects
  `--dangerously-skip-permissions` when `uid == 0`. The container
  Dockerfile creates a `neura` user; the entrypoint drops privileges via
  `gosu` before exec.
- **OpenRouter proxy port collision.** The SDK backend picks a free port
  at startup; if launched twice (e.g. two workers on the same host), the
  second instance fails to bind. Mitigation: process-wide singleton via
  the class-level `_proxy` attribute.
- **Subprocess never returns.** Long Codex/CLI runs without TTY can hang;
  `SessionManager` tracks PIDs so callers can `terminate()` on cancel.
- **Non-Anthropic model in CLI backend.** The Claude CLI accepts only
  Anthropic models. Sending `gpt-4o` through `ClaudeCLIBackend` fails with
  a CLI-side error; mitigation is to set the agent's `backend:` to
  `claude_agent_sdk` for non-Anthropic models so the proxy routes them.
- **MCP server in agent definition not configured.** If an
  `AgentDefinition.mcp_servers` entry is missing from `mcp_servers/*.yaml`,
  the SDK backend raises at dispatch time. Validated at registry load.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | env | `""` | SDK backend + direct Anthropic calls. |
| `OPENROUTER_API_KEY` | env | `""` | OpenRouter chat + proxy. |
| `AGENT_DIR` | env | `agents/` | Directory walked by `AgentRegistry.load_from_directory`. |
| `WORK_DIR` | env | platform tmp | Per-run scratch passed to `backend.run`. |
| `agent.backend` | YAML | required | One of `claude_agent_sdk`, `claude_cli`, `codex`, `openrouter`. |
| `agent.model` | YAML | required | Backend-specific model id. |
| `agent.mcp_servers` | YAML | `[]` | Names of YAML configs in `mcp_servers/` to attach. |

## Governing decisions

- [ADR-0002 — Agent backend choice][adr2]

## References

- Tool budget: [`tool-budget.md`](tool-budget.md)
- Flow runner (caller): [`flow-runner.md`](flow-runner.md)
- Encyclopedia: [`../encyclopedia/agents.md`](../encyclopedia/agents.md)

[base]: ../../src/neura/agents/base.py
[schema]: ../../src/neura/agents/schema.py
[registry]: ../../src/neura/agents/registry.py
[sdk]: ../../src/neura/agents/claude_agent_sdk_backend.py
[cli]: ../../src/neura/agents/claude_cli.py
[codex]: ../../src/neura/agents/providers/codex_provider.py
[or_chat]: ../../src/neura/agents/openrouter_chat.py
[or_proxy]: ../../src/neura/agents/openrouter_proxy.py
[chat_agent]: ../../src/neura/agents/chat_agent.py
[prompt]: ../../src/neura/agents/prompt_assembler.py
[session]: ../../src/neura/agents/session_manager.py
[parser]: ../../src/neura/agents/output_parser.py
[adr2]: ../decisions/0002-agent-backend-choice.md
