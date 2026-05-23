---
doc_id: projects.009-langfuse-integration
title: 009. Langfuse Integration (LLM Tracing + Chat Feedback Wiring)
section: projects
type: spec
doc_kind: project_spec
status: shipped
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Langfuse-specific integration deep-dive. Companion to the broader observability project (005). Covers the precise wiring between every LLM call site, every tool invocation, the chat feedback pipeline, the OpenRouter cost/usage adapter, and Langfuse's generation / span / score primitives — with secret-redaction masking applied before any payload crosses the network.
machine_summary: "Langfuse integration project spec covering the Python SDK wiring (langfuse package), client factory with auth keys + host, observation lifecycle (start_langfuse_observation / update_langfuse_observation / end_langfuse_observation), cost + usage adapter (usage_details_from_llm_usage, cost_details_from_llm_usage mapping LLMUsage to Langfuse shape), chat feedback pipeline (feedback_value_to_langfuse_boolean, submit_langfuse_user_thumbs_score writing a boolean score onto the originating generation), secret redaction (mask_langfuse_payload + redact_secrets), and Neura tag metadata applied per trace (repo / env / agent_id / flow_name / user_id / tenant_id) via PR #166 (commit c3acd75)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- langfuse
- observability
- tracing
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.005-observability
  - architecture.observability
disclosure_group: overview
source_paths:
  md: docs/projects/009-langfuse-integration/spec.md
  html: docs/projects/009-langfuse-integration/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-project-author
  change_type: updated
  summary: Filled spec from src/neura/observability/langfuse.py, commit c0300fe, and PR #166.
  content_changed: true
  reviewers: []
  related_pr: null
order: 9
summary: Langfuse integration spec — Python SDK wiring, observation lifecycle, cost/usage adapters, chat feedback pipeline, secret-redaction masking, Neura tag metadata. Pairs with project 005.
---

# 009. Langfuse Integration (LLM Tracing + Chat Feedback Wiring)

> **Companion HTML:** [spec.html](spec.html)
> **Companion project:** [005-observability/spec.md](../005-observability/spec.md) — the broader observability rollout that this Langfuse integration is the concrete substrate for.

## Problem

Project [005-observability](../005-observability/spec.md) selected Langfuse as the LLM observability surface per [ADR-0007](../../decisions/0007-langfuse-observability-and-chat-feedback.md), but the selection alone does not ship code. To actually trace every LLM call, every tool call, and every thumbs-up/down click, the Langfuse Python SDK needs to be wired into the Neura request lifecycle with care around five sharp edges:

1. **Trace tree shape.** Langfuse organizes traces as `trace → span → generation`. Neura's request path is `flow → agent → tool` (where the agent emits one or more LLM `generation`s, and tools emit `span`s). These map naturally but only if the call sites use the right helper and pass parent IDs correctly.
2. **Cost + usage shape.** Neura uses a `LLMUsage` dataclass internally (input/output/total tokens, dollar cost). Langfuse expects `usage_details` and `cost_details` shaped differently per Langfuse version. The adapter must isolate this.
3. **Boolean scores for thumbs feedback.** Langfuse supports several score types (numeric, boolean, categorical); for thumbs up/down the boolean score is right. The wiring must compute the right `feedback_score_id` so the score attaches to the originating generation, not a sibling trace.
4. **Secret leakage.** Langfuse stores trace payloads. If the OpenRouter request body (which contains `Authorization: Bearer …`) reaches Langfuse, the API key is exfiltrated to the observability provider. A redaction pipeline must run before every payload crosses the network.
5. **Optional dependency.** Langfuse must be opt-in. When `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` are unset, every helper must no-op silently so the app runs identically in dev / preview / on-host without Langfuse credentials.

## Goal

Ship the Langfuse Python SDK wiring such that: (a) every LLM call site (OpenRouter proxy, agent backends, chat agent) creates a Langfuse generation with the right parent trace; (b) every tool call creates a Langfuse span under the active generation; (c) thumbs up/down from the chat UI writes a boolean score to the originating generation; (d) every payload is masked before crossing the network; (e) Neura-specific metadata tags (repo / env / agent_id / flow_name / user_id / tenant_id) attach to every trace for cohort slicing; (f) the app runs identically with Langfuse credentials unset.

## Non-goals

- **The broader observability narrative.** Project [005](../005-observability/spec.md) owns the rationale, the Sentry posture decision, the structlog discipline, the APM scope. This project is the Langfuse-specific wiring.
- **Distributed traces across services.** Auth-server is untraced. Frontend RUM is out of scope.
- **A custom Langfuse dashboard.** We use Langfuse's hosted UI.
- **Sample rate / cost cap logic.** Currently we trace 100%; sampling is deferred.
- **Self-hosted Langfuse migration.** Hosted Langfuse is fine; self-host is a follow-on if data residency demands it.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Settings | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (optional, defaults to cloud) | `src/neura/config.py` |
| Client factory | `get_langfuse_client(settings)` — cached factory; returns `None` when keys unset | `src/neura/observability/langfuse.py` |
| Flush hook | `flush_langfuse(settings)` — called at request end + shutdown to ensure background queue drains | `src/neura/observability/langfuse.py` |
| Observation lifecycle | `start_langfuse_observation(client, kind, name, …)`, `update_langfuse_observation(observation, **fields)`, `end_langfuse_observation(observation)`, `observation_ids(observation)` | `src/neura/observability/langfuse.py` |
| Cost + usage adapter | `usage_details_from_llm_usage(usage: LLMUsage) -> dict[str, int] \| None`, `cost_details_from_llm_usage(usage: LLMUsage) -> dict[str, float] \| None` | `src/neura/observability/langfuse.py` |
| Secret redaction | `mask_langfuse_payload(data, **_)` (entry point for Langfuse SDK's `mask` parameter), `redact_secrets(data, _depth=0)`, `_is_secret_key(key)`, `_redact_secret_strings(value)` | `src/neura/observability/langfuse.py` |
| Chat feedback | `feedback_value_to_score(value)`, `feedback_value_to_langfuse_boolean(value)`, `feedback_score_id(...)`, `submit_langfuse_user_thumbs_score(...)` | `src/neura/observability/langfuse.py` |
| Tag metadata | Per-trace tags `{repo, env, agent_id, flow_name, user_id, tenant_id}` applied at trace creation (PR #166) | call sites in `src/neura/agents/`, `src/neura/flows/` |
| Call-site wiring | OpenRouter proxy + agent backends + chat agent create `generation` observations | `src/neura/agents/openrouter_proxy.py`, `src/neura/agents/chat_agent.py`, `src/neura/agents/claude_agent_sdk_backend.py` |
| Tool wiring | Tool registry executor wraps every tool invocation in a `span` observation | `src/neura/tools/` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Trust boundary | `mask_langfuse_payload` is wired as the Langfuse SDK `mask` parameter. `redact_secrets` recursively walks request payloads, masks keys matched by `_is_secret_key` (curated set of `api_key`, `authorization`, `bearer`, `token`, `secret`, …), and applies `_redact_secret_strings` to value bodies for Bearer/JWT shape patterns. Recursion is bounded by `_depth` to prevent stack overflow on cyclic structures. |
| Reversibility | Langfuse is opt-in. `get_langfuse_client()` returns `None` when keys unset. Every helper checks for `None` and returns immediately. App runs identically without Langfuse. |
| Observability | Every LLM invocation → `generation`; every tool call → `span`; every chat feedback → `boolean score` attached to the originating generation. Trace tree mirrors Neura's flow → agent → tool hierarchy. |
| Async-first | Langfuse SDK has a background flush thread; helpers are sync wrappers that enqueue cheaply (no event loop blocking). |
| Idempotency | `feedback_score_id(...)` derives a deterministic ID per `(message_id, score_name)` so resubmitting a thumbs vote upserts the score (no duplicate scores on retry). |
| Tenant scope | Trace metadata carries `tenant_id`; the Langfuse UI's tag-filter UX is used for per-tenant cohort views. |
| ADR cited | Per [ADR-0007](../../decisions/0007-langfuse-observability-and-chat-feedback.md), Langfuse selection + chat-feedback wiring. |

## Tag metadata (PR #166 / commit c3acd75)

Every Langfuse trace is tagged with:

| Tag | Source | Why |
|---|---|---|
| `repo` | env var or detected repo | Cohort by repository (`neura`, `pepper`, …) |
| `env` | env var (`prod`, `staging`, `dev`) | Filter prod traces from preview traces |
| `agent_id` | active agent backend (`claude-sdk`, `claude-cli`, `codex`, `openrouter-proxy`) | Slice by backend |
| `flow_name` | active flow (`coding_task`, `slack_mention`, `pr_review`, …) | Slice by entry point |
| `user_id` | per-request user (when authenticated) | Per-user debugging |
| `tenant_id` | active tenant from `tenant_context` | Multi-tenancy cohort |

These tags are applied as Langfuse trace tags (not metadata) so the Langfuse UI filter chips work on them out of the box.

## Tests / verification

| Gate | How |
|---|---|
| Client factory | Cached across calls; returns `None` when settings unset; constructed with `(public_key, secret_key, host)` when present. |
| Observation lifecycle | Each helper no-ops when client is `None`. With client, `start` returns an observation handle; `update` adds fields; `end` flushes. `observation_ids(handle)` returns `(trace_id, observation_id)` tuple. |
| Cost + usage adapter | `usage_details_from_llm_usage(None)` returns `None`. With usage, returns the Langfuse-expected `{input, output, total}` dict (or empty dict when all values are 0). `cost_details_from_llm_usage` similar with dollar floats. |
| Secret redaction | `redact_secrets({"api_key": "sk-xxx"})` returns `{"api_key": "***"}`. Deep recursion masks nested keys. `_redact_secret_strings("Bearer eyJ...")` masks the JWT payload. Cyclic refs do not stack-overflow (bounded by `_depth`). |
| Chat feedback | `feedback_value_to_langfuse_boolean({"up"})` returns `1`, `"down"` returns `0`. `feedback_score_id(message_id, score_name)` is deterministic. `submit_langfuse_user_thumbs_score` upserts on rerun. |
| Tag metadata | Every traced request in the test suite carries the six required tags. |
| Integration (gated) | Live test against Langfuse staging emits a trace and asserts it appears in the API. |

## Exit criteria

- [x] Langfuse Python SDK wired via `get_langfuse_client()` cached factory.
- [x] Settings (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`) added to `src/neura/config.py`.
- [x] Observation lifecycle helpers shipped (`start`, `update`, `end`, `observation_ids`).
- [x] Cost + usage adapter shipped (`usage_details_from_llm_usage`, `cost_details_from_llm_usage`).
- [x] Secret redaction pipeline shipped (`mask_langfuse_payload` + `redact_secrets` + `_is_secret_key` + `_redact_secret_strings`).
- [x] Chat feedback helpers shipped (`feedback_value_to_score`, `feedback_value_to_langfuse_boolean`, `feedback_score_id`, `submit_langfuse_user_thumbs_score`).
- [x] Every LLM call site creates a `generation`.
- [x] Every tool call creates a `span`.
- [x] Thumbs up/down writes a boolean score to the originating generation.
- [x] Six-tag metadata applied per trace (PR #166 / commit c3acd75).
- [x] App runs identically with Langfuse env vars unset.
- [x] Commits landed: c0300fe (initial rollout), c3acd75 (Neura tags), ca3b633 (PR #166 merge), b6a21ae (PR #165 merge).

## Open questions

1. **Frontend → backend trace propagation.** Currently each LLM call starts a fresh trace; propagating a `trace_id` from the chat UI so a whole chat session forms one trace is a v1.1.
2. **Span vs generation for tool calls that call LLMs.** A tool that internally invokes an LLM (e.g., a summarization tool) is currently modeled as `span` + nested `generation`; verify Langfuse UI displays this cleanly.
3. **Cost adapter version drift.** Langfuse SDK versions occasionally change the `usage_details` / `cost_details` keys. Pin the SDK version + add a version-compat test.
4. **PII in trace bodies.** Beyond secrets, request bodies may contain user PII (names, emails). Decision deferred to a privacy review; current posture is "trace bodies include user content; rely on Langfuse access controls."

## References

- ADR: [decisions/0007-langfuse-observability-and-chat-feedback.md](../../decisions/0007-langfuse-observability-and-chat-feedback.md) — Langfuse selection.
- Companion project: [005-observability/spec.md](../005-observability/spec.md) — broader observability rollout.
- Architecture: [architecture/observability.md](../../architecture/observability.md).
- Commits: c0300fe (initial), c3acd75 (Neura tags).
- PRs: #166 (Neura tags), #165 (related Langfuse work).
- Source: `src/neura/observability/langfuse.py`.
