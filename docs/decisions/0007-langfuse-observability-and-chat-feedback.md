---
doc_id: decisions.0007-langfuse-observability-and-chat-feedback
title: 0007. Langfuse Observability + Chat Feedback
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Neura uses Langfuse as the LLM observability platform. Every agent
  call emits a trace; every Slack chat message persists langfuse_trace_id and langfuse_observation_id
  so user thumbs-up/down reactions submit a user-thumbs score back to the trace. Boundary
  code masks secrets before they leave Neura.
machine_summary: Langfuse client is instantiated lazily via get_langfuse_client(settings)
  and cached per (public_key, host) tuple. Outbound payloads pass through a redaction
  layer (REDACTION_PLACEHOLDER, MAX_REDACTION_DEPTH=8, _SAFE_KEY_NAMES allowlist).
  User thumbs Slack reactions invoke submit_langfuse_user_thumbs_score with the trace_id
  and observation_id persisted on the message row.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- observability
- agents
- slack
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0002-agent-backend-choice
disclosure_group: decisions
source_paths:
  md: docs/decisions/0007-langfuse-observability-and-chat-feedback.md
  html: docs/decisions/0007-langfuse-observability-and-chat-feedback.html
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
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — Langfuse as the LLM observability platform; trace IDs
    persisted on chat messages enable user-thumbs feedback round-trip; mask-at-boundary
    for secrets.
  content_changed: true
  reviewers: []
  related_pr: null
order: 70
summary: Architecture decision — Langfuse is Neura's LLM observability platform with
  thumbs feedback persisted via trace IDs on chat rows.
---

# 0007. Langfuse Observability + Chat Feedback

> **Companion HTML:** [0007-langfuse-observability-and-chat-feedback.html](0007-langfuse-observability-and-chat-feedback.html)

- Status: accepted
- Decision date: 2026-Q2 (commit `c0300fe` — "feat(observability): add Langfuse tracing and chat feedback")
- Deciders: @abhirup
- Historical ticket: none
- Shipped surface: `src/neura/observability/langfuse.py`, `src/neura/slack/feedback.py`, chat message storage

## Context

Agent runs need observability that goes beyond structured logs:

- **Trace structure.** A single agent turn fans out into many LLM calls, tool invocations, and sub-agent spawns. Flat log lines don't capture the parent/child relationship; a tree view does.
- **Token and cost accounting.** OpenRouter rebates and Anthropic billing both report token usage per call. Aggregating per-flow, per-user, per-day requires call-level cost data colocated with the trace.
- **User feedback.** When an operator gives a thumbs-up or thumbs-down on a Slack reply, we need that signal to land on the *exact LLM call* that produced the reply — not just "the chat session" — so prompt-engineering retrospectives can ground in concrete bad turns.

`structlog` covers application logging but not call-tree visualization, token aggregation, or score-back-to-trace. We need a dedicated LLM observability product.

## Decision

Adopt Langfuse as Neura's LLM observability platform. The integration is shipped as a thin client-boundary module that handles client construction, secret masking, and the chat-feedback round-trip. Trace IDs are persisted on chat message rows so user reactions can score the originating trace.

### §1 — Langfuse is the canonical LLM observability platform

[`src/neura/observability/langfuse.py`][langfuse-mod] is the single boundary between Neura and Langfuse. The module exports `get_langfuse_client(settings)`, which instantiates the client lazily and caches by `(public_key, host)` tuple. Calling code never imports the Langfuse SDK directly.

### §2 — Mask-at-boundary for secrets in trace payloads

LLM trace payloads include prompts, completions, and tool I/O — which can contain API keys, Slack tokens, user PII, and customer data. The module enforces a redaction layer before any payload leaves Neura:

- `REDACTION_PLACEHOLDER = "[REDACTED]"` substitutes for sensitive values.
- `MAX_REDACTION_DEPTH = 8` bounds recursion into nested structures.
- `_SAFE_KEY_NAMES` is an allowlist of metadata-shaped keys (`cached_tokens`, `completion_tokens`, `session_id`, …) that are safe to pass through unredacted.
- Pattern matchers redact anything resembling a bearer token, an Anthropic/OpenAI key prefix, or an email address inside free-form text.

The redaction is conservative — false positives (over-redaction) are acceptable; false negatives (token leaks to Langfuse) are not.

### §3 — Trace IDs persist on chat message rows

Every chat message row stores three nullable columns:

- `langfuse_trace_id` — the parent trace for the assistant turn.
- `langfuse_observation_id` — the specific LLM call that generated this message.
- `langfuse_score_id` — populated when the user reacts (so reactions are idempotent).

These columns are written by the chat agent at message-creation time, before the bytes hit the database.

### §4 — Slack thumbs reactions score the trace

[`src/neura/slack/feedback.py`][slack-feedback] handles 👍 / 👎 reactions on Slack messages that map to chat assistant turns. The handler:

1. Looks up the chat message by Slack `ts`.
2. Reads `langfuse_trace_id` and `langfuse_observation_id`.
3. Calls `submit_langfuse_user_thumbs_score(trace_id, observation_id, score)` which sends a `user-thumbs` score via the Langfuse client.
4. Persists `langfuse_score_id` so a thumbs-down → thumbs-up flip updates the existing score rather than creating a duplicate.

The score name is `LANGFUSE_USER_THUMBS_SCORE_NAME = "user-thumbs"` (constant for stable analytics queries).

### §5 — Langfuse is optional, not load-bearing

`get_langfuse_client` returns `None` when `LANGFUSE_PUBLIC_KEY` is unset. Every consumer guards with `if client is None: return` so a missing Langfuse deployment does not break chat or agent flows — only observability is degraded.

## Consequences

### Positive

- Operators get a tree-shaped view of every agent turn including sub-agent spawns and MCP tool calls.
- Per-trace token + cost accounting comes for free; no need to roll our own aggregator.
- User thumbs reactions map to specific LLM calls, enabling fine-grained "bad turn" datasets for prompt regression testing.
- Secret masking at the boundary means a Langfuse access leak does not equal a Neura secret leak.

### Negative

- Langfuse is a third-party SaaS dependency. Outages degrade observability but not chat itself (per §5).
- The redaction layer has to be kept current as new secret-shaped patterns emerge (new API key prefixes, new token formats). False negatives are silent until found in a Langfuse trace audit.
- Trace ID columns on `messages` are nullable forever — old rows from pre-Langfuse era won't populate them. Analytics queries must defend against NULL.

### Neutral

- The `user-thumbs` score name is convention, not enforced by Langfuse. Cross-team consistency requires team discipline.

## Alternatives considered

1. **LangSmith.** Considered, rejected — vendor-locked to LangChain idioms and our agent stack is Claude SDK + Codex, not LangChain.
2. **Roll-our-own (DB tables for traces).** Rejected — re-implements span tree visualization, cost aggregation, and the score UI we'd want anyway. Langfuse is purpose-built for this.
3. **OpenTelemetry + Grafana.** Considered for general APM; complements rather than replaces Langfuse. OTel spans don't surface LLM-specific data (token counts, prompt previews) the way Langfuse does.

## Implementation outline

1. `src/neura/observability/langfuse.py` exports `get_langfuse_client`, `submit_langfuse_user_thumbs_score`, and the redaction helpers. Lazy client construction; per-key cache.
2. Agents call `get_langfuse_client()` and emit traces/observations at call boundaries. The Claude SDK + OpenRouter proxy paths both instrument here.
3. Chat agent writes `langfuse_trace_id` and `langfuse_observation_id` to the message row in the same transaction as the message body.
4. `src/neura/slack/feedback.py` is the Slack reaction handler. It reads the persisted IDs and submits the score.
5. Settings: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (defaults to cloud); all optional.
6. Tests at `tests/test_observability_langfuse.py`, `tests/slack/test_feedback.py`.

## Open questions

- Whether to enforce a redaction-coverage contract test that fuzzes payloads containing known-shape secrets and asserts they're masked. Today the redaction is by inspection; adversarial coverage would catch new prefix patterns earlier.
- Cost aggregation queries are run ad-hoc in the Langfuse UI; a daily rollup into Neura's own DB would let us alert on per-user runaway cost. Tracked as a follow-up.

[langfuse-mod]: ../../src/neura/observability/langfuse.py
[slack-feedback]: ../../src/neura/slack/feedback.py
