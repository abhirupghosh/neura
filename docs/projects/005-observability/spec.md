---
doc_id: projects.005-observability
title: 005. Observability (Tracing + Structured Logs + Chat Feedback)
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
human_summary: Observability rollout. Introduced Langfuse tracing for every LLM call (with secret-redaction masking), end-user chat feedback (thumbs up/down → Langfuse boolean score), Neura-specific metadata tagging, and structured-log discipline. Companion project 009 holds the deeper Langfuse-specific integration spec.
machine_summary: "Observability project spec covering Langfuse client wiring, observation lifecycle helpers, cost/usage adapters, Neura-specific Langfuse metadata tags (commit c3acd75 / PR #166), chat feedback pipeline (thumbs up/down → Langfuse boolean score), and secret-redaction masking (mask_langfuse_payload + redact_secrets) before any payload reaches Langfuse. Sentry kept opt-in."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- observability
- langfuse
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
  - architecture.observability
  - projects.009-langfuse-integration
  - projects.008-compliance-audit
disclosure_group: overview
source_paths:
  md: docs/projects/005-observability/spec.md
  html: docs/projects/005-observability/spec.html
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
  summary: Filled spec from commit c0300fe (Langfuse rollout), c3acd75 (Neura tag metadata), and src/neura/observability/ code.
  content_changed: true
  reviewers: []
  related_pr: null
order: 5
summary: Observability rollout — Langfuse tracing, chat feedback, structured logs, secret-redaction masking. Shipped in commit c0300fe.
---

# 005. Observability (Tracing + Structured Logs + Chat Feedback)

> **Companion HTML:** [spec.html](spec.html)
> **Companion project:** [009-langfuse-integration/spec.md](../009-langfuse-integration/spec.md) — the Langfuse-specific integration deep-dive.

## Problem

Through 2025 Q4, Neura had **no LLM-call observability**. Every chat invocation, every agent tool call, every OpenRouter proxy round-trip executed without a trace. Three concrete failure modes followed:

1. **Production triage blackout.** When a chat response was slow, garbled, or wrong, there was no way to inspect the actual provider request/response, the model + temperature in flight, the tool calls invoked, or the token + cost breakdown. The only signal was structlog JSON on stderr — useful but not connected to a per-conversation view.
2. **No feedback signal.** Users could thumbs-up / thumbs-down a chat response in the frontend, but the feedback existed only in `chat_messages.feedback` and was never connected to the corresponding LLM trace. No way to ask "which model + prompt combination drives the most thumbs-downs?"
3. **No cost attribution per call.** OpenRouter returns token + dollar costs per response; we logged them but they were not aggregated per-conversation, per-user, per-flow. Cost-per-flow analysis required hand-grepping logs.

Per [ADR-0007](../../decisions/0007-langfuse-observability-and-chat-feedback.md), Langfuse was selected as the LLM observability surface for: (a) self-hosted option (data residency), (b) thumbs-up/down score primitives, (c) cost + usage adapter shape, (d) trace tree shape that maps cleanly onto Neura's flow → agent → tool call hierarchy.

## Goal

Ship LLM-call observability such that every LLM invocation, tool call, and chat-feedback event produces a Langfuse trace, with secret-redaction masking applied before any payload reaches Langfuse, Neura-specific metadata tags applied for cohort slicing, and the chat-feedback pipeline wiring thumbs up/down to the originating Langfuse generation's boolean score.

## Non-goals

- **Sentry rollout.** Sentry remains opt-in via `SENTRY_AUTH_TOKEN`; per the audit (project 008), it was identified but not added in this rollout. A Sentry initiative is a separate project.
- **APM / RED-style metrics.** Latency histograms, throughput counters, and Prometheus scrape endpoints are out of scope. The Langfuse trace shape provides per-call latency; aggregate APM is deferred.
- **Distributed tracing across services.** This project covers traces inside Neura's FastAPI process. The auth-server (Node.js) is untraced.
- **Frontend RUM.** No frontend Real User Monitoring (Sentry RUM, LogRocket) in scope.
- **A retention / aggregation surface for Langfuse data.** We query Langfuse's hosted UI; no custom dashboards.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Langfuse client | Cached factory + flush hook + Pydantic Settings fields | `src/neura/observability/langfuse.py`, `src/neura/config.py` |
| Observation lifecycle | `start_langfuse_observation`, `update_langfuse_observation`, `end_langfuse_observation`, `observation_ids` | `src/neura/observability/langfuse.py` |
| Cost + usage adapter | `usage_details_from_llm_usage`, `cost_details_from_llm_usage` (map `LLMUsage` → Langfuse shape) | `src/neura/observability/langfuse.py` |
| Secret redaction | `mask_langfuse_payload`, `redact_secrets`, `_is_secret_key`, `_redact_secret_strings` — applied before every payload reaches Langfuse | `src/neura/observability/langfuse.py` |
| Chat feedback | `feedback_value_to_score`, `feedback_value_to_langfuse_boolean`, `feedback_score_id`, `submit_langfuse_user_thumbs_score` — wires `chat_messages.feedback` to Langfuse boolean score | `src/neura/observability/langfuse.py` |
| Neura metadata | Tag every Langfuse trace with `{repo, env, agent_id, flow_name, user_id, tenant_id}` (commit c3acd75 / PR #166) | `src/neura/observability/langfuse.py`, agent + flow call sites |
| Wiring | Every LLM call site (OpenRouter proxy, agent backends, chat agent) creates a Langfuse generation and reports cost + usage at end | `src/neura/agents/openrouter_proxy.py`, `src/neura/agents/chat_agent.py`, `src/neura/agents/claude_agent_sdk_backend.py` |
| Structured logs | Existing structlog JSON-to-stderr posture preserved; trace IDs (`trace_id`, `observation_id`) attached to log records for cross-reference | structlog `processor` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Trust boundary | `mask_langfuse_payload` + `redact_secrets` ensure no API key, bearer token, or user secret crosses the network to Langfuse. `_is_secret_key` matches a curated set of key names (`api_key`, `authorization`, `bearer`, `token`, `secret`, …); `_redact_secret_strings` masks the value. |
| Observability | Every LLM invocation produces a Langfuse generation; every tool call produces a Langfuse span; the trace hierarchy mirrors flow → agent → tool. |
| Async-first | Langfuse SDK calls are wrapped in `async def` helpers and never block the event loop (Langfuse SDK ships a background flush thread). |
| Reversibility | Langfuse is opt-in via `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`. When unset, `get_langfuse_client()` returns `None` and every helper is a no-op. App runs identically without Langfuse. |
| Tenant scope | Trace metadata carries `tenant_id` so cohort slicing in the Langfuse UI respects multi-tenancy. |
| ADR cited | Per [ADR-0007](../../decisions/0007-langfuse-observability-and-chat-feedback.md), Langfuse is the LLM observability surface; chat feedback writes a boolean score on the originating generation. |

## Tests / verification

| Gate | How |
|---|---|
| Client factory | Langfuse client constructed when settings present; returns `None` when unset; cached across calls. |
| Observation lifecycle | Helpers no-op when client is `None`; build correct payload shape when client is present. |
| Cost + usage adapter | `usage_details_from_llm_usage` produces the `{input, output, total}` shape Langfuse expects; `cost_details_from_llm_usage` produces dollar floats. |
| Secret redaction | `redact_secrets` masks every key in the curated set; `_redact_secret_strings` masks Bearer/JWT shape values; deep recursion is bounded by `_depth`. |
| Chat feedback | `feedback_value_to_score` maps `{up: 1, down: 0}`; `feedback_value_to_langfuse_boolean` maps `{up: 1, down: 0}`; `submit_langfuse_user_thumbs_score` writes the score to the right generation ID. |
| End-to-end | Live integration test against Langfuse staging (gated behind env var) sends a trace, asserts it shows up in the API. |

## Exit criteria

- [x] `src/neura/observability/langfuse.py` exists with client factory + observation helpers + cost/usage adapter + redaction pipeline + chat-feedback helpers.
- [x] Langfuse settings (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`) wired in `src/neura/config.py`.
- [x] Every OpenRouter proxy / agent backend / chat agent call site creates a Langfuse generation.
- [x] Every tool call produces a Langfuse span.
- [x] `chat_messages.feedback` writes a Langfuse boolean score to the corresponding generation.
- [x] Neura-specific metadata tags applied (commit c3acd75 — PR #166: repo, env, agent_id, flow_name, user_id, tenant_id).
- [x] Secret redaction masking applied before every payload reaches Langfuse.
- [x] When Langfuse env vars unset, the app runs identically (no errors, no traces).
- [x] Commit landed: c0300fe (`feat(observability): add Langfuse tracing and chat feedback`).

## Open questions

1. **Sample rate / cost cap** — Langfuse charges per ingested event. At current volume we trace 100%; if volume scales 100x we will need a sampling strategy. Tracked.
2. **Retention policy** — Langfuse hosted retention defaults are good enough for now; self-host migration is a future option if data residency demands it.
3. **Sentry integration** — out of scope for this project. A follow-on observability project covers Python error reporting.
4. **Frontend → backend trace propagation** — currently each LLM call starts a fresh Langfuse trace. Propagating a `trace_id` from the frontend so a chat session forms one trace is a v1.1.

## References

- ADR: [decisions/0007-langfuse-observability-and-chat-feedback.md](../../decisions/0007-langfuse-observability-and-chat-feedback.md) — Langfuse selection + chat-feedback wiring.
- Architecture: [architecture/observability.md](../../architecture/observability.md) — current observability posture.
- Companion project: [009-langfuse-integration/spec.md](../009-langfuse-integration/spec.md) — Langfuse-specific integration deep-dive.
- Related project: [008-compliance-audit/spec.md](../008-compliance-audit/spec.md) — surfaced the observability gap.
- Commits: c0300fe (Langfuse rollout), c3acd75 (Neura tag metadata).
- PRs: #166 (Neura Langfuse tags).
- Source: `src/neura/observability/langfuse.py`.
