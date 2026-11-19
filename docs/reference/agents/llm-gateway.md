---
doc_id: reference.agents.llm-gateway
title: LLM Gateway Client and Model Catalog
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-16'
last_reviewed_at: '2026-10-04'
review_due_at: '2027-01-02'
review_cadence: 90d
human_summary: Reference for Neura's single LLM path - the Vercel AI Gateway client in
  src/neura/llm/gateway.py and the CHAT_MODELS catalog in src/neura/llm/models.py -
  covering request options, reasoning effort, usage and cost, error mapping, and the
  read-time fallback for retired model ids.
machine_summary: gateway_client(api_key=None) -> AsyncOpenAI(base_url=https://ai-gateway.vercel.sh/v1,
  api_key=AI_GATEWAY_API_KEY); request_options(reasoning_effort, stream)
  -> reasoning_effort, stream_options.include_usage, extra_body.providerOptions.gateway.zeroDataRetention;
  error_detail(exc) -> GatewayErrorDetail(status, type, code, message). CHAT_MODELS is the
  interactive catalog (default openai/gpt-6.1-sol, background openai/gpt-6-luna);
  resolve_model, resolve_reasoning_effort, gateway_reasoning_effort,
  model_and_effort_from_prefs, stored_reasoning_by_model, estimate_cost_usd. Callers -
  agents/gateway_chat.py (stream_completion, summarize_title_with_usage), agents/todo_extraction.py,
  sales/field_enrich.py GatewayFieldExtractor. LLMUsage.from_response reads usage.cost.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- llm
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
  - reference.config
disclosure_group: reference
source_paths:
  md: docs/reference/agents/llm-gateway.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-16'
  author: cursor
  change_type: updated
  summary: Catalog section now points at CHAT_MODELS. Sol remains the default and Luna the background model. Reasoning effort is snapped or omitted per model.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Replaced the OpenRouter proxy reference (module deleted) with the Vercel AI Gateway
    client and GPT-6 catalog reference.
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

# LLM Gateway Client and Model Catalog

Every Neura LLM call goes through the Vercel AI Gateway's OpenAI-compatible
Chat Completions API ([ADR-0029][adr]). Two modules own that path:
[`llm/gateway.py`][gateway] (client, request options, error normalization) and
[`llm/models.py`][models] (the model catalog). OpenRouter, its proxy, provider
pins and `:nitro` model ids are gone.

## Model catalog

| Constant | Id | Used for |
|---|---|---|
| `SOL`, `DEFAULT_CHAT_MODEL`, `SLACK_DEFAULT_CHAT_MODEL` | `openai/gpt-6.1-sol` | Web `/chat` and Slack default |
| `LUNA`, `BACKGROUND_MODEL` | `openai/gpt-6-luna` | Chat titles, to-do capture, sales extraction, automation briefs |

`CHAT_MODELS` is the full interactive list (OpenAI Astra, Sol, Terra, and Luna;
Gemini 4 Hydrogen, Argon, and Carbon; Claude Sonnet 5.5, Opus 5.5, and Haiku 5.5;
DeepSeek V4.1 Flash, Qwen 4 Max, Llama 4 Maverick, Kimi K3.1 Pro, GLM 5.3,
Mistral Large 4, and GPT OSS 120B). Claude Fable models are not included. The
frontend picker (`frontend/src/components/chat/IntelligencePicker.tsx`) mirrors
the same ids. A selected chat model id is sent to the gateway unchanged.

```python
resolve_model(model, default=DEFAULT_CHAT_MODEL) -> str            # retired ids -> default
resolve_reasoning_effort(model, effort) -> "low" | "medium" | "high"  # invalid -> "medium"
model_and_effort_from_prefs(prefs, default_model) -> (model, effort)  # users.model_reasoning_prefs
stored_reasoning_by_model(prefs) -> dict                           # drops retired models
estimate_cost_usd(model, *, prompt_tokens, completion_tokens, cached_tokens=0, cache_write_tokens=0)
```

Writes reject, reads fall back: `POST /api/chats/{id}/messages` and the
automations create/patch routes answer 422 for a model outside the catalog;
stored preferences and automation `model_config` naming a retired model resolve
to the default when read.

## Client and request options

```python
gateway_client(api_key: str | None = None) -> AsyncOpenAI
request_options(*, reasoning_effort=None, stream=False) -> dict
```

- `gateway_client()` uses `settings.AI_GATEWAY_API_KEY` unless a key is passed.
- `reasoning_effort` is sent as the standard OpenAI field; the gateway maps it
  to the serving provider. The picker offers `low`, `medium`, and `high`.
  `gateway_reasoning_effort` keeps that value when the model accepts it, snaps
  to the nearest accepted effort otherwise (a tie keeps the higher effort), and
  returns nothing when the model has no effort control so the field is omitted.
- `stream=True` adds `stream_options: {"include_usage": true}` so the last
  chunk carries usage and cost.
- Every request carries `providerOptions.gateway.zeroDataRetention: true`, so
  only providers with a ZDR agreement serve it; there is no setting to turn it off.

Callers: `agents/gateway_chat.py` (`stream_completion`, `summarize_title_with_usage`),
`agents/todo_extraction.py` (`extract_todos`), `sales/field_enrich.py`
(`GatewayFieldExtractor`). Titles, to-do capture and sales extraction use
`reasoning_effort="low"`.

## Usage and cost

`LLMUsage.from_response(response, requested_model=...)` in [`llm_usage.py`][usage]
normalizes a response or the final stream chunk. Observed gateway usage shape:

```json
{"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16,
 "completion_tokens_details": {"reasoning_tokens": 0},
 "prompt_tokens_details": {"cached_tokens": 0},
 "cache_creation_input_tokens": 0,
 "cost": 3.6e-06, "market_cost": 3.6e-06, "gateway_cost": 3.6e-06, "is_byok": false}
```

`usage.cost` (USD) lands in `llm_usage_events.cost_credits` with
`metadata.cost_source = "gateway"`. When no cost is reported the catalog list
price is used and `cost_source` is `"estimated"`. The response `id` is the
gateway generation id (`gen_...`) and is stored as `provider_request_id`.

## Errors

`error_detail(exc)` returns `GatewayErrorDetail(status, type, code, message)`
from either error shape the gateway sends:

```json
{"error": {"message": "Model 'openai/x' not found", "type": "model_not_found", "param": {"modelId": "openai/x"}}}
{"error": "No ZDR (Zero Data Retention) providers available for model: x", "type": "no_providers_available", "statusCode": 400}
```

`gateway_chat` maps them to chat `ErrorEvent.error_type`: `model_not_found`,
`invalid_credentials` (401 / `authentication_error`), `rate_limit_exceeded`,
`insufficient_credits` (402), `model_unavailable` (`no_providers_available`,
503), `request_timeout`, `bad_gateway` (502 or connection error),
`gateway_timeout` (504), `internal_server_error`, otherwise `bad_request`.

## Configuration

| Setting | Default | Purpose |
|---|---|---|
| `AI_GATEWAY_API_KEY` | `""` | Gateway key (Infisical `prod`). Also used by jev. |
| `chat_title_model` | `openai/gpt-6-luna` | Title summaries. |
| `TODO_CAPTURE_MODEL` | `openai/gpt-6-luna` | Slack to-do extraction. |
| `SALES_EXTRACT_MODEL` | `openai/gpt-6-luna` | Sales field extraction. |

[adr]: ../../decisions/0029-vercel-ai-gateway-gpt6.md
[gateway]: ../../../src/neura/llm/gateway.py
[models]: ../../../src/neura/llm/models.py
[usage]: ../../../src/neura/llm_usage.py
