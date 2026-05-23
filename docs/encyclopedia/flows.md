---
doc_id: encyclopedia.flows
title: "Flows — Glossary"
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
human_summary: "Glossary for flows — definition, runner, trigger, event, fanout, idempotency key, run record."
machine_summary: "Defines FlowDefinition, FlowResult, NormalizedEvent, EventRouter, FlowRegistry, idempotency key, run record for the Neura flow subsystem."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.flow-runner
  - architecture.webhook-fanout
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/flows.md
  html: docs/encyclopedia/flows.html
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

# Flows — Glossary

> **Companion HTML:** [flows.html](flows.html)

Glossary for the event-driven flow subsystem. Code lives in
[`src/neura/flows/`][flows] (definitions) and
[`src/neura/router/`][router] (dispatch). Architecture:
[`flow-runner.md`](../architecture/flow-runner.md).

## Flow

A class implementing [`FlowDefinition`][base] with a `name`,
`description`, `matches(event)` predicate, and `async execute(event,
context)`. Eight ship: `CodingTaskFlow`, `CLICodingTaskFlow`,
`SlackMentionFlow`, `SlackThreadReplyFlow`, `PRCommentReviewerFlow`,
`ProjectConstructFlow`, `ReviewResponseFlow`, `MergeCleanupFlow`.

## Runner / EventRouter

The dispatch loop in [`router/router.py`][router_router]. `route(event)`
walks the `FlowRegistry` and returns the **first** matching flow. The
order of registration matters — register narrow flows before broad ones.

## Trigger

The (source, event_type) pair that causes a flow to match. E.g. the
`CodingTaskFlow` triggers on `source=linear, event_type=Issue,
action=updated` when the Linear ticket carries a `coding-task` label.

## Event / NormalizedEvent

The provider-agnostic shape carrying a webhook payload after the source
adapter has normalized it. Fields: `source`, `event_type`, `action`,
`payload`. Defined in [`events/normalized.py`][event].

## Fanout

The parallel forwarding step in [`server/webhook_fanout.py`][fanout].
Reads `/tmp/neura-agents/port-registry.json` for active agent
worktrees, re-signs the payload, and POSTs to each subscribed slot.
Independent of `EventRouter.route` — both run on the same webhook.

## Idempotency key

The `(source, source_event_id)` tuple on
`IngestEventRepository.enqueue_event`. Postgres unique constraint
refuses duplicates so re-deliveries don't double-materialize the event.

## Run record

A `FlowResult` instance returned by `flow.execute`. Carries `success`,
`output`, `duration_seconds`, `error`. Logged as `flow_executed` with
structured fields; not persisted to a `flow_runs` table in v1 — the
ingest ledger is the source of truth for what happened.

## Flow context dict

The second arg to `execute(event, context)`. Built per-call by the
caller (the webhook handler or the Slack callback) and contains the
Slack client, MCP manager, repository handles, lifecycle manager,
Linear token manager, and graph-grounding service. Not a registered
type — a plain `dict` for flexibility.

## Failure modes

- **Order-sensitive shadowing.** A broad flow registered before a
  narrow one consumes the event first; the narrow flow never matches.
  Mitigation: register narrow first.
- **Long flow blocks webhook ACK.** Slack expects 200 within 3s; long
  flows must `respond_with("ack")` early or run heavy work in a
  background task.
- **Flow raises unhandled.** Returns 500 → upstream retries; rely on
  per-flow idempotency.

## References

- Architecture: [`../architecture/flow-runner.md`](../architecture/flow-runner.md)
- Webhook fanout: [`../architecture/webhook-fanout.md`](../architecture/webhook-fanout.md)

[flows]: ../../src/neura/flows/
[router]: ../../src/neura/router/
[base]: ../../src/neura/flows/base.py
[router_router]: ../../src/neura/router/router.py
[event]: ../../src/neura/events/normalized.py
[fanout]: ../../src/neura/server/webhook_fanout.py
