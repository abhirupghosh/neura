---
doc_id: decisions.0029-vercel-ai-gateway-gpt6
title: "0029. Vercel AI Gateway and the GPT-6 Model Catalog for Every Neura LLM Call"
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-04'
last_updated: '2026-10-04'
last_reviewed_at: '2026-10-04'
review_due_at: '2027-01-02'
review_cadence: 90d
human_summary: Every Neura LLM call (web chat, Slack answers, chat titles, to-do capture, sales field extraction, automation model configs) moves from OpenRouter to the Vercel AI Gateway's OpenAI-compatible API, and the model list collapses to two GPT-6 models - GPT-6.1 Sol for interactive reasoning and GPT-6 Luna for background work. The chat and automations APIs reject any other model on write; stored preferences and automation configs that name a retired model fall back to the default on read. Gateway-reported cost is recorded per call. OpenRouter provider pins, :nitro ids, OPENROUTER_API_KEY and the per-model reasoning body hacks are removed.
machine_summary: "Client: neura.llm.gateway.gateway_client() = AsyncOpenAI(base_url=https://ai-gateway.vercel.sh/v1, api_key=settings.AI_GATEWAY_API_KEY). Catalog: neura.llm.models.CHAT_MODELS = {openai/gpt-6.1-sol, openai/gpt-6-luna}; DEFAULT_CHAT_MODEL = SLACK_DEFAULT_CHAT_MODEL = openai/gpt-6.1-sol; BACKGROUND_MODEL = openai/gpt-6-luna (chat_title_model, TODO_CAPTURE_MODEL, SALES_EXTRACT_MODEL, automations ModelConfig.model_id). Request shape: standard reasoning_effort (low|medium|high), stream_options.include_usage for streams, providerOptions.gateway.zeroDataRetention on every request. Write path: ConversationMessageRequest.model and ModelConfigPayload.model_id/fallback_model validated against the catalog (422). Read path: model_and_effort_from_prefs() and effective_model_config() resolve retired ids to the default. Usage: LLMUsage.from_response() reads usage.cost (USD) into cost_credits with cost_source=gateway, else estimates from catalog list price (cost_source=estimated); provider label vercel-ai-gateway. Errors: gateway error.type (model_not_found, authentication_error, rate_limit_exceeded, no_providers_available) mapped to chat ErrorEvent types."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agents
- api
- llm
related_docs:
  implements: []
  depends_on:
  - decisions.0014-infisical-secrets-management
  governed_by: []
  verified_by: []
  supersedes:
  - decisions.0002-agent-backend-choice
  superseded_by: []
  related_to:
  - decisions.0020-hybrid-automation-recipe-storage
  - architecture.agent-backends
  - reference.agents.llm-gateway
  - reference.config
disclosure_group: decisions
source_paths:
  md: docs/decisions/0029-vercel-ai-gateway-gpt6.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: created
  summary: ADR authored with the OpenRouter to Vercel AI Gateway port and the GPT-6 catalog switch.
  content_changed: true
  reviewers: []
  related_pr: null
order: 290
summary: Architecture decision — every Neura LLM call goes through the Vercel AI Gateway, and the only models are GPT-6.1 Sol (interactive) and GPT-6 Luna (background).
---

# 0029. Vercel AI Gateway and the GPT-6 Model Catalog for Every Neura LLM Call

- Status: accepted
- Decision date: 2026-10-04
- Deciders: @abhirup
- Supersedes: [ADR-0002](0002-agent-backend-choice.md) (its OpenRouter proxy and multi-backend
  choice; the Claude SDK / Claude CLI / Codex backends it describes were already removed). Also
  replaces the DeepSeek default named in [ADR-0020](0020-hybrid-automation-recipe-storage.md) for
  automation `model_config`.
- Shipped surface: `src/neura/llm/gateway.py`, `src/neura/llm/models.py`,
  `src/neura/agents/gateway_chat.py`, `src/neura/llm_usage.py`, `src/neura/server/api_chats.py`,
  `src/neura/server/api_automations.py`, `src/neura/automations/base.py`,
  `frontend/src/components/chat/IntelligencePicker.tsx`

## Context and Problem Statement

Neura's LLM calls went to OpenRouter with a seven-model chat picker (Claude Sonnet 4.6, GPT-5.5,
GPT-5.4, GPT-5.4 Mini, DeepSeek V4 Pro, gpt-oss-120b, GLM 4.7) plus separately chosen models for
titles (GPT-5.4 nano), to-do capture (gpt-oss-120b `:nitro`), sales extraction (Kimi K2) and
automations (DeepSeek V4 Pro). Keeping that working needed OpenRouter-specific machinery: provider
pins with fallbacks (a hard pin once took Slack down with a 429), `:nitro` throughput suffixes, an
Anthropic `thinking` budget body for one family and an OpenRouter `reasoning` body for the rest.

Neura already holds a Vercel AI Gateway key in Infisical for the jev evaluation models (project
033). The founder decided on 2026-10-04 to put every Neura LLM call on the gateway and to replace
every model with the GPT-6 family.

## Decision

### §1 — One gateway client

`neura.llm.gateway.gateway_client()` returns `AsyncOpenAI(base_url="https://ai-gateway.vercel.sh/v1",
api_key=settings.AI_GATEWAY_API_KEY)`. Chat streaming, chat titles, to-do capture and sales field
extraction all use it. `request_options()` is the only place request extensions are built:

- reasoning is the standard `reasoning_effort` field (the gateway aliases it to `reasoning.effort`
  and maps it to the serving provider);
- streams set `stream_options.include_usage` so the last chunk carries usage;
- every request sets `providerOptions.gateway.zeroDataRetention: true` (founder decision
  2026-10-04: Vercel and its providers retain nothing). The gateway then routes only to
  providers with a ZDR agreement and fails rather than fall back; verified live for Luna
  (OpenAI/Azure, Bedrock skipped) and Sol. There is no off switch.

There are no provider pins and no model fallbacks: the gateway routes each model itself (observed
execution order for both models: OpenAI, then Bedrock, then Azure).

### §2 — Two models

| Id | Name | Used for |
|---|---|---|
| `openai/gpt-6.1-sol` | GPT-6.1 Sol | Web `/chat` default, Slack default — interactive reasoning |
| `openai/gpt-6-luna` | GPT-6 Luna | Chat titles, to-do capture, sales extraction, automation briefs |

The catalog lives in `neura.llm.models.CHAT_MODELS` and is mirrored by the frontend picker. GPT-6
Terra does not exist on the gateway (only `openai/gpt-5.6-terra`), so it is not offered.
`DEFAULT_AGENT_MODEL` (read by nothing) and `SALES_KIMI_MODEL` (renamed `SALES_EXTRACT_MODEL`) are
removed.

### §3 — Reject on write, fall back on read

The chat API (`ConversationMessageRequest.model`, `reasoning_effort`) and the automations API
(`ModelConfigPayload.model_id`, `fallback_model`, `reasoning_effort`) answer 422 for anything
outside the catalog. Stored state is never migrated: a user's saved `default_model` /
`reasoning_by_model` and an automation's `model_config` that name a retired model resolve to the
default when read (`model_and_effort_from_prefs`, `effective_model_config`), and retired entries
are pruned the next time preferences are written. Settings-provided model ids are resolved the same
way.

### §4 — Cost is what the gateway reports

The gateway returns `usage.cost` (USD) plus `market_cost`, `gateway_cost` and `is_byok` on every
response, streamed or not. `LLMUsage.from_response()` stores it in `llm_usage_events.cost_credits`
and tags `metadata.cost_source = "gateway"`. If a response lacks a cost, Neura estimates it from the
catalog's list price (Sol: $2 / $10 per million input / output tokens; Luna: $0.10 / $0.50) and
tags `"estimated"`. The usage provider label is `vercel-ai-gateway`.

### §5 — Errors keep the chat error vocabulary

Gateway errors arrive as `{"error": {"message", "type", "param"}}` (for example `type:
model_not_found` with HTTP 404) or, for routing failures, a flat `{"error": "...", "type":
"no_providers_available", "statusCode": 400}`. `neura.llm.gateway.error_detail()` reads both, and
the chat stream maps them onto the existing `ErrorEvent.error_type` values the frontend already
renders.

## Consequences

### Positive

- One provider, one key, one request shape. The provider-pin, `:nitro`, and per-family reasoning
  code is gone.
- Cost per call is exact and needs no OpenRouter credit conversion.
- The model list cannot drift between frontend and backend unnoticed: the backend rejects unknown
  ids.

### Negative

- Users who had picked a retired model land on Sol until they pick again. This is intended; no
  data migration was written.
- Two models give less choice than seven. Adding a model is a catalog entry in two files.
- Sol costs more per token than the previous Slack default (GLM 4.7). Background work moved to
  Luna, which is cheaper than every model it replaced.

### Neutral

- `llm_usage_events.cost_credits` keeps its name; the value was already USD under OpenRouter.
- The OpenRouter key stays in Infisical until the deploy is verified; remove it afterwards.

## Considered Alternatives

1. **Stay on OpenRouter, only swap models.** Rejected: keeps the pin and reasoning-body machinery
   and a second LLM vendor next to the gateway key we already hold.
2. **Call OpenAI directly.** Rejected: loses gateway routing across OpenAI, Bedrock and Azure,
   per-request ZDR, and the shared spend reporting jev already uses.
3. **Migrate stored preferences in SQL.** Rejected: read-time fallback is enough, is reversible,
   and needs no migration on the main app DB.
