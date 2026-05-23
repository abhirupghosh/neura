---
doc_id: encyclopedia.observability
title: "Observability — Glossary"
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
human_summary: "Glossary for observability — trace, span, generation, score, feedback, session, dataset, prompt."
machine_summary: "Defines Langfuse trace, span, generation, score (incl. user-thumbs), feedback, session_id, prompt, dataset, structlog event for the Neura observability subsystem."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- observability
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
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/observability.md
  html: docs/encyclopedia/observability.html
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

# Observability — Glossary

> **Companion HTML:** [observability.html](observability.html)

Glossary for tracing and feedback. Code lives in
[`src/neura/observability/`][obs]. Governed by [ADR-0007][adr7].
Architecture: [`observability.md`](../architecture/observability.md).

## Trace

A Langfuse `trace` object representing one logical unit of work — one
chat turn, one flow run. Trace ids are persisted on
`conversation_messages.langfuse_trace_id` so feedback can map back.

## Span

A child operation of a trace. Used for non-LLM work that's still worth
timing (DB queries, MCP calls, tool dispatches). Created via
`client.span(name=..., trace_id=...)`.

## Generation

A child of a trace specifically for LLM completions. Carries `model`,
`input`, `output`, `usage` (token counts), `cost` (from `LLMUsage`).
The most-watched object in the Langfuse UI.

## Score

A numeric or categorical label attached to a trace. Neura uses one
score name: `user-thumbs` (`+1` / `-1`) for Slack reaction + frontend
thumbs feedback.

## Feedback

The end-user signal that flips a score. Two paths: Slack reactions on a
Neura response message (`+1` / `-1`) handled by
[`slack/feedback.py`][slack_fb], and `POST /api/chats/.../feedback`
from the frontend.

## Session id

Langfuse's grouping key. Neura uses `conversation_id` as `session_id`
so all turns in one chat collapse into one Langfuse session.

## Prompt

A Langfuse-managed prompt template (not used heavily today — Neura
composes prompts in-code via `PromptAssembler`). Reserved for future
A/B testing.

## Dataset

A Langfuse collection of evaluation inputs + expected outputs. Used by
the `neura eval` CLI (see [`src/neura/eval/`][eval]) to regression-test
retrieval and agents.

## structlog event

A JSON log line emitted via `structlog.get_logger(__name__)`. Every
module logs through structlog; production renderer is JSON, dev is
human-readable.

## Redaction

The depth-8 dict walk in [`langfuse.py`][lf] that strips secret-keyed
values (`api_key`, `token`, etc.) before any payload reaches Langfuse
or structlog. New secret-shaped fields must include a recognized name
or suffix.

## Failure modes

- **Langfuse keys missing.** Client returns `None`; every call site
  guards on `if client is not None`. No-op in dev.
- **Score-before-trace.** Langfuse 404s if the trace hasn't landed yet.
  Mitigated by ordering — feedback can only arrive after the reply.
- **Non-standard secret field.** Won't be redacted. Add to
  `_SECRET_KEY_NAMES`.
- **Deep nesting beyond depth 8.** Passes through unredacted.
  Mitigation: shallow payloads.

## References

- Architecture: [`../architecture/observability.md`](../architecture/observability.md)
- Runbook: [`../runbooks/debug-langfuse.md`](../runbooks/debug-langfuse.md)
- ADR-0007: [`../decisions/0007-langfuse-observability.md`](../decisions/0007-langfuse-observability.md)

[obs]: ../../src/neura/observability/
[lf]: ../../src/neura/observability/langfuse.py
[slack_fb]: ../../src/neura/slack/feedback.py
[eval]: ../../src/neura/eval/
[adr7]: ../decisions/0007-langfuse-observability.md
