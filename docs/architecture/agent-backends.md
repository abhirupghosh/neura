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
last_updated: '2026-11-16'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of Neura's LLM path — ChatAgent streaming over the Vercel AI Gateway. Sol stays the chat default and Luna the background model; the interactive catalog is the gateway ids in CHAT_MODELS. Request shaping, usage/cost, errors, and the retired multi-backend design."
machine_summary: "ChatAgent (agents/chat_agent.py) -> gateway_chat.stream_completion -> neura.llm.gateway.gateway_client() (AsyncOpenAI at https://ai-gateway.vercel.sh/v1, AI_GATEWAY_API_KEY). Catalog neura.llm.models.CHAT_MODELS; default openai/gpt-6.1-sol (chat + Slack); background openai/gpt-6-luna (titles, to-do capture, sales extraction, automations). Selected chat model id is sent unchanged. Tool loop with max tool calls, usage recorded per turn in llm_usage_events with gateway-reported cost. Claude SDK/CLI/Codex backends and the OpenRouter proxy were removed; agents/providers keeps only a cursor stub."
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
  - decisions.0029-vercel-ai-gateway-gpt6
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
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-16'
  author: cursor
  change_type: updated
  summary: Interactive catalog is CHAT_MODELS. Sol stays the default and Luna the background model. The selected chat model id is sent to the gateway unchanged.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Rewrote for the Vercel AI Gateway + GPT-6 catalog (ADR-0029); the Claude SDK/CLI, Codex and OpenRouter proxy backends this page described no longer exist.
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
order: 3
summary: "Architecture of the LLM path — ChatAgent over the Vercel AI Gateway with GPT-6.1 Sol and GPT-6 Luna."
---

# Agent Backends — Architecture

Neura has one LLM path. `ChatAgent` streams chat completions from the
**Vercel AI Gateway** ([ADR-0029][adr29]) using a two-model GPT-6 catalog.
The four-backend design of [ADR-0002][adr2] (Claude Agent SDK, Claude CLI,
Codex, OpenRouter proxy) is gone: those modules were deleted, and
`agents/providers/` keeps only a `cursor` stub for coding-task providers.
Background coding runs in the Modal sandbox harness ([ADR-0022][adr22]), not
here.

## Components

| Component | Source | Purpose |
|---|---|---|
| `ChatAgent` | [`agents/chat_agent.py`][chat_agent] | Persists a chat turn, assembles messages + MCP tools, runs the tool loop, records usage, traces to Langfuse. |
| `stream_completion` | [`agents/gateway_chat.py`][gateway_chat] | One streamed gateway completion as typed events (`message.created`, `message.delta`, `tool.start`, `done`, `error`). |
| `summarize_title_with_usage` | [`agents/gateway_chat.py`][gateway_chat] | Non-streaming 4-6 word title on Luna. |
| `gateway_client`, `request_options`, `error_detail` | [`llm/gateway.py`][gateway] | The single `AsyncOpenAI` client and the only place gateway request extensions are built. |
| Model catalog | [`llm/models.py`][models] | `CHAT_MODELS` (Sol default, Luna background, plus the rest of the interactive gateway list); read-time fallback for retired ids; list prices. |
| `LLMUsage` | [`llm_usage.py`][usage] | Normalizes usage + gateway-reported cost from a response or final stream chunk. |
| `SlackChatHarness` | [`slack/chat_harness.py`][harness] | Runs the same `ChatAgent` for Slack mentions and thread replies. |
| `extract_todos` | [`agents/todo_extraction.py`][todo] | One JSON-mode completion on Luna for Slack to-do capture. |
| `GatewayFieldExtractor` | [`sales/field_enrich.py`][sales] | One JSON-mode completion on Luna per sales field. |

## Model selection

| Caller | Model | Override |
|---|---|---|
| Web `/chat` | `openai/gpt-6.1-sol` | Request body `model` / `reasoning_effort` (catalog only, else 422); saved per user in `users.model_reasoning_prefs`. |
| Slack mention / thread reply | `openai/gpt-6.1-sol` | The user's saved web preference, if it names a catalog model. |
| Chat titles | `openai/gpt-6-luna` | `chat_title_model` setting. |
| To-do capture | `openai/gpt-6-luna` | `TODO_CAPTURE_MODEL` setting. |
| Sales extraction | `openai/gpt-6-luna` | `SALES_EXTRACT_MODEL` setting. |
| Automations | `openai/gpt-6-luna` | Per-automation `model_config.model_id` (catalog only). |

Any stored or configured id outside the catalog resolves to the default for
that caller when read; nothing is migrated.

## Data flow

```
POST /api/chats/{id}/messages            Slack @mention / thread reply
        │ model + effort (validated)              │ saved prefs or Sol
        └──────────────┬──────────────────────────┘
                       ▼
                   ChatAgent ── MCP tools (MCPToolsetSelector)
                       │  tool loop (chat_max_tool_calls)
                       ▼
          gateway_chat.stream_completion
                       │ reasoning_effort, stream_options.include_usage
                       ▼
     gateway_client() ── HTTPS ──► ai-gateway.vercel.sh/v1/chat/completions
                       │                 └─ routes to OpenAI / Bedrock / Azure
                       ▼
     DoneEvent(usage) ──► llm_usage_events (cost_credits = usage.cost, USD)
                       └► Langfuse generation (neura.gateway.chat_completion)
```

## Lifecycle of a chat turn

1. **Resolve** — `api_chats._resolve_model_reasoning` takes the body's model
   and effort, else the user's saved choice, else Sol / `medium`.
2. **Persist** — the user message and an empty `streaming` assistant message
   are written.
3. **Stream** — each loop turn calls `stream_completion` with the MCP tools
   still under budget. Tool calls are executed between turns and fed back as
   `tool` messages.
4. **Account** — every `done` event records an `llm_usage_events` row
   (`provider = vercel-ai-gateway`, `metadata.cost_source`).
5. **Title** — the first turn of a conversation adds a Luna title summary.
6. **Finalize** — the assistant message is completed with content blocks,
   tool calls and Langfuse ids.

## Failure modes

- **Unknown model in a request.** 422 from the chat or automations API before
  any gateway call.
- **Gateway rejects the request.** Mapped to `ErrorEvent` (`model_not_found`,
  `invalid_credentials`, `rate_limit_exceeded`, `insufficient_credits`,
  `model_unavailable` for `no_providers_available`, ...) and persisted on the
  assistant message; the frontend `ErrorBanner` renders it.
- **Tool budget exhausted.** One final completion without tools so the user
  still gets an answer.
- **Truncated or filtered output.** `finish_reason` `length` /
  `content_filter` become `context_length_exceeded` / `content_filter`.
- **Missing key.** The client sends a placeholder key; the gateway answers 401
  (`invalid_credentials`). Title and to-do calls swallow the error.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `AI_GATEWAY_API_KEY` | Infisical `prod` | `""` | Every LLM call (and jev). |
| `chat_max_tool_calls` | env | `25` | Per-turn tool-call budget. |
| `chat_title_model` | env | `openai/gpt-6-luna` | Title model. |
| `TODO_CAPTURE_MODEL` | env | `openai/gpt-6-luna` | To-do extraction model. |
| `SALES_EXTRACT_MODEL` | env | `openai/gpt-6-luna` | Sales extraction model. |

## Governing decisions

- [ADR-0029 — Vercel AI Gateway and the GPT-6 model catalog][adr29]
- [ADR-0002 — Agent backend choice][adr2] (superseded)

## References

- Gateway reference: [`../reference/agents/llm-gateway.md`](../reference/agents/llm-gateway.md)
- Tool budget: [`tool-budget.md`](tool-budget.md)
- Encyclopedia: [`../encyclopedia/agents.md`](../encyclopedia/agents.md)

[chat_agent]: ../../src/neura/agents/chat_agent.py
[gateway_chat]: ../../src/neura/agents/gateway_chat.py
[gateway]: ../../src/neura/llm/gateway.py
[models]: ../../src/neura/llm/models.py
[usage]: ../../src/neura/llm_usage.py
[harness]: ../../src/neura/slack/chat_harness.py
[todo]: ../../src/neura/agents/todo_extraction.py
[sales]: ../../src/neura/sales/field_enrich.py
[adr29]: ../decisions/0029-vercel-ai-gateway-gpt6.md
[adr2]: ../decisions/0002-agent-backend-choice.md
[adr22]: ../decisions/0022-modal-sandbox-coding-harness.md
