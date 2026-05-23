---
doc_id: architecture.observability
title: "Observability Architecture"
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
human_summary: "Architecture of tracing (Langfuse), structured logs, chat feedback, secret redaction."
machine_summary: "Langfuse client boundary in observability/langfuse.py emits traces + generations + scores; redaction pipeline strips secrets by key name + suffix + nested depth-8 walk; chat feedback (Slack reactions, /chats/feedback) maps to Langfuse user-thumbs score."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- observability
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.observability
  - architecture.agent-backends
recommended_next_docs:
- encyclopedia.observability
- architecture.agent-backends
disclosure_group: reference
source_paths:
  md: docs/architecture/observability.md
  html: docs/architecture/observability.html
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
order: 6
summary: "Architecture of tracing (Langfuse), structured logs, chat feedback, Sentry posture."
---

# Observability Architecture

> **Companion HTML:** [observability.html](observability.html)

Neura traces every agent call and chat turn through Langfuse (commit
c0300fe established this per [ADR-0007][adr7]) and logs everything else
through structlog with a redaction pipeline that scrubs ~20 secret-name
patterns. User feedback (Slack thumbs, frontend thumbs) maps to a
Langfuse score named `user-thumbs` so token-cost and user-quality can be
joined in the Langfuse UI.

## Components

| Component | Source | Purpose |
|---|---|---|
| `langfuse._get_client` | [`observability/langfuse.py`][lf] | Cached client factory keyed by `(public_key, secret_key, host)`. Returns `None` when Langfuse is not configured. |
| `redact` | [`observability/langfuse.py`][lf] | Depth-8 walk over dicts/lists/tuples. Replaces secret-keyed values with `[REDACTED]`. Honors `_SECRET_KEY_NAMES`, `_SECRET_KEY_SUFFIXES`, and `_SAFE_KEY_NAMES` allowlist. |
| `LANGFUSE_USER_THUMBS_SCORE_NAME` | [`observability/langfuse.py`][lf] | Score name `"user-thumbs"` used by all feedback paths. |
| `LLMUsage` | [`llm_usage.py`][llm_usage] | DTO carrying token counts + cost + model; written to Langfuse generation cost fields. |
| `record_slack_reaction_feedback` | [`slack/feedback.py`][slack_fb] | Maps Slack `+1` / `-1` reactions on a Neura chat response into a Langfuse score + `conversations.feedback` row. |
| `chat feedback route` | [`server/api_chats.py`][api_chats] | `POST /api/chats/{id}/messages/{msg_id}/feedback` — frontend thumbs path. Writes same Langfuse score. |
| `structlog config` | [`logging_config.py`][log_cfg] | JSON renderer for production, console for dev. All modules pull a logger via `structlog.get_logger(__name__)`. |

## Data flow

```
ChatAgent.run / AgentBackend.run
  │
  ├─► langfuse.client.generation(
  │       name=<agent.name>,
  │       model=<model_id>,
  │       input=redact(messages),
  │       output=redact(completion),
  │       usage=LLMUsage,
  │   )
  │
  ▼
Langfuse Cloud — trace, generation, cost
  ▲
  │
record_slack_reaction_feedback ── score(name="user-thumbs", value=+1|-1)
  │                                  trace_id resolved from
  │                                  conversation_messages.langfuse_trace_id
  ▼
api_chats.feedback ── same score path

structlog
  │ event="chat.turn.completed", duration_ms=…, model=…, tokens=…
  ▼
stdout (JSON in prod) → log aggregator
```

## Lifecycle

1. **Client construction** — First call to `_get_client(settings)`
   instantiates the Langfuse client with `(public_key, secret_key, host)`
   and caches it module-level. Missing keys → `None`; downstream calls
   guard with `if client is None`.
2. **Trace per chat turn** — `ChatAgent.run` opens a Langfuse trace,
   attaches `session_id = conversation_id`, and writes one generation per
   model call (including tool-call rounds).
3. **Trace per flow run** — Flows that call agents inherit the agent
   backend's tracing; flows that don't call agents write a manual span
   via `client.span(...)`.
4. **Score on feedback** — Slack reaction or HTTP feedback resolves the
   `langfuse_trace_id` from the persisted message row and calls
   `client.score(trace_id=..., name="user-thumbs", value=…)`.
5. **Flush** — Langfuse batches; the client's background flusher dispatches
   on a timer. No explicit flush call.

## Failure modes

- **Langfuse not configured → silent skip.** Every call site guards on
  `client is not None`. Production should always have keys; dev runs
  fine without them.
- **Secret leaks through a non-standard key name.** The redaction
  pipeline is name-based (key matches `_SECRET_KEY_NAMES` or ends with
  one of `_SECRET_KEY_SUFFIXES`). A novel-named field like
  `tunnel_credentials` won't be caught. Mitigation: add to
  `_SECRET_KEY_NAMES`; covered by `tests/test_observability_redact.py`.
- **Deep nesting beyond depth 8** — values past `MAX_REDACTION_DEPTH`
  are passed through unredacted. Mitigation: shallow payloads in
  generation calls; opt-out by passing pre-redacted strings.
- **Slack feedback for non-Neura messages** — `record_slack_reaction_feedback`
  refuses to score if the message isn't linked to a `conversation_messages`
  row. Logs `slack.feedback_skipped`.
- **Out-of-order trace creation** — Score-before-trace returns a Langfuse
  404. Mitigated by ordering: trace is written synchronously on the
  reply path; feedback can only arrive after the user has seen the reply.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `LANGFUSE_PUBLIC_KEY` | env | `""` | Langfuse project public key. |
| `LANGFUSE_SECRET_KEY` | env | `""` | Langfuse project secret key. |
| `LANGFUSE_HOST` | env | `https://cloud.langfuse.com` | Self-host pointer if needed. |
| `LOG_LEVEL` | env | `INFO` | structlog filter level. |

## Governing decisions

- [ADR-0007 — Langfuse observability + chat feedback][adr7]

## References

- Encyclopedia: [`../encyclopedia/observability.md`](../encyclopedia/observability.md)
- Agent backends: [`agent-backends.md`](agent-backends.md)
- Runbook: [`../runbooks/debug-langfuse.md`](../runbooks/debug-langfuse.md)

[lf]: ../../src/neura/observability/langfuse.py
[llm_usage]: ../../src/neura/llm_usage.py
[slack_fb]: ../../src/neura/slack/feedback.py
[api_chats]: ../../src/neura/server/api_chats.py
[log_cfg]: ../../src/neura/logging_config.py
[adr7]: ../decisions/0007-langfuse-observability.md
