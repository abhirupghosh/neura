---
doc_id: architecture.flow-runner
title: "Flow Runner"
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
human_summary: "Architecture of the event-driven flow runner — dispatch, state, retries, observability."
machine_summary: "Event-driven runner: NormalizedEvent ← adapter; EventRouter picks first matching FlowDefinition from FlowRegistry; flow.execute returns FlowResult. Eight flows ship: coding_task, cli_coding_task, merge_cleanup, pr_comment_reviewer, project_construct, review_response, slack_mention, slack_thread_reply."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- flows
- router
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  - architecture.webhook-fanout
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.agent-backends
  - architecture.observability
  - encyclopedia.flows
recommended_next_docs:
- encyclopedia.flows
- architecture.agent-backends
- architecture.webhook-fanout
disclosure_group: reference
source_paths:
  md: docs/architecture/flow-runner.md
  html: docs/architecture/flow-runner.html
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
order: 4
summary: "Architecture of the event-driven flow runner — dispatch, state, retries, observability."
---

# Flow Runner

> **Companion HTML:** [flow-runner.html](flow-runner.html)

Flows are the unit of automated work in Neura. A normalized event from a
source adapter (GitHub PR opened, Linear ticket commented, Slack mention)
is matched against the registry, the first flow whose `matches()` returns
`True` is selected, and its `execute()` runs to completion before
emitting a `FlowResult`. Flows own agent dispatch, but not transport or
auth — those live one level up in [`webhook-fanout`](webhook-fanout.md)
and the chat router.

## Components

| Component | Source | Purpose |
|---|---|---|
| `FlowDefinition` ABC | [`flows/base.py`][base] | Defines `name`, `description`, `matches(event)`, `execute(event, context)`. |
| `FlowResult` | [`flows/base.py`][base] | `success: bool`, `output: str`, `duration_seconds`, `error`. |
| `NormalizedEvent` | [`events/normalized.py`][event] | `source` (`github` / `linear` / `slack` / …), `event_type`, `action`, `payload`. |
| `FlowRegistry` | [`router/registry.py`][registry] | Holds the list of registered flows; `get_matching_flows(event)`. |
| `EventRouter` | [`router/router.py`][router] | `route(event)` returns the first matching flow; `route_all_for_repo(...)` adds repo-aware filtering (NEURA-306). |
| `CodingTaskFlow` | [`flows/coding_task.py`][coding] | Linear ticket → Claude Agent SDK coding run + PR. |
| `CLICodingTaskFlow` | [`flows/cli_coding_task.py`][cli_coding] | Same shape but uses Claude CLI subprocess. |
| `SlackMentionFlow` | [`flows/slack_mention.py`][slack_mention] | `@neura` in Slack → chat-style reply. |
| `SlackThreadReplyFlow` | [`flows/slack_thread_reply.py`][slack_reply] | Reply in an existing Slack thread Neura is participating in. |
| `PRCommentReviewerFlow` | [`flows/pr_comment_reviewer.py`][pr_reviewer] | New GitHub PR comment → triage + reply. |
| `ProjectConstructFlow` | [`flows/project_construct.py`][project] | Set up a project shell after Linear project event. |
| `ReviewResponseFlow` | [`flows/review_response.py`][review] | Greptile review → automated fixes. |
| `MergeCleanupFlow` | [`flows/merge_cleanup.py`][merge] | Post-merge worktree + branch cleanup. |

## Data flow

```
Adapter (github/linear/slack/...)
  │  parse_*_event → NormalizedEvent
  ▼
Webhook route / Slack callback
  │  EventRouter.route(event)
  ▼
FlowRegistry.get_matching_flows(event)   ← walks flows in registration order
  │  first flow whose .matches(event) == True
  ▼
flow.execute(event, context)             ← context dict from app state:
  │                                        slack_client, mcp_manager, repos,
  │                                        lifecycle_manager, llm_usage_repo,
  │                                        graph_grounding_service, …
  │
  ├─ AgentRegistry.get(flow.agent_name)
  ├─ backend.run(prompt, work_dir, env)
  ├─ tool calls (MCP per agent definition)
  └─ side effects (PR comment, Slack reply, GitHub PR, …)
  │
  ▼
FlowResult(success, output, duration_seconds, error)
  │
  ▼  log structured fields: flow, source, event_type, success, duration
Webhook handler returns 200/202
```

## Lifecycle

1. **Bootstrap** — `bootstrap.create_app_context` instantiates one
   `FlowRegistry` and registers every flow class explicitly (no
   discovery), then constructs `EventRouter(registry=flow_registry)`.
2. **Event arrival** — A webhook handler calls
   `parse_<source>_event(payload, headers)` from `server/adapters/` and
   builds a `NormalizedEvent`. Slack's Bolt callback does the same in
   `_on_slack_event` ([`main.py`][main]).
3. **Match + dispatch** — `EventRouter.route(event)` walks the registry
   in order, returns the first match. If none matches, logs
   `no_matching_flow` and exits 200.
4. **Execute** — The handler builds a context dict containing the Slack
   client, MCP manager, repository handles, lifecycle manager, optional
   Linear token manager, and graph-grounding service, then `await
   flow.execute(event, context)`.
5. **Logging** — Result is logged as `flow_executed` with `flow`,
   `success`, `duration` so traces can be correlated with Langfuse via
   the agent's session id.

## Failure modes

- **No matching flow.** Silent at the handler level (200 OK, logged as
  `no_matching_flow`). Intentional — many webhook events have no
  automation hook.
- **Flow raises.** `FlowResult.success = False` is the *expected*
  failure path; flows should catch and convert their own errors. An
  uncaught exception bubbles up to the handler, which logs and returns
  500 — the webhook source will retry. Mitigate with idempotency keys
  inside each flow's mutation steps.
- **Long-running flow blocks webhook ACK.** Slack expects a 200 within
  3 seconds. Slack flows must `respond_with("ack")` early or run the
  heavy work in a background task. The webhook handler in
  `_on_slack_event` already returns control to Bolt before
  `flow.execute` completes for non-blocking events.
- **Order-sensitive matches.** `EventRouter.route` returns the *first*
  match in registration order. Registering a broad flow before a
  narrow one shadows the narrow one. Mitigation: register most-specific
  flows first; use `route_all` (test surface) to catch shadowing.

## Configuration

Flows are not configured via env vars; their behavior is fixed by the
class. Wiring happens in `bootstrap.create_app_context`.

## Governing decisions

No flow-runner-specific ADR — the dispatcher predates the ADR cadence.
Individual flows reference their own ADRs (e.g. coding task flow → ADR-0011
PRD orchestrator) when they instantiate a cross-cutting decision.

## References

- Encyclopedia: [`../encyclopedia/flows.md`](../encyclopedia/flows.md)
- Webhook fan-out: [`webhook-fanout.md`](webhook-fanout.md)
- Agent dispatch: [`agent-backends.md`](agent-backends.md)

[base]: ../../src/neura/flows/base.py
[event]: ../../src/neura/events/normalized.py
[registry]: ../../src/neura/router/registry.py
[router]: ../../src/neura/router/router.py
[coding]: ../../src/neura/flows/coding_task.py
[cli_coding]: ../../src/neura/flows/cli_coding_task.py
[slack_mention]: ../../src/neura/flows/slack_mention.py
[slack_reply]: ../../src/neura/flows/slack_thread_reply.py
[pr_reviewer]: ../../src/neura/flows/pr_comment_reviewer.py
[project]: ../../src/neura/flows/project_construct.py
[review]: ../../src/neura/flows/review_response.py
[merge]: ../../src/neura/flows/merge_cleanup.py
[main]: ../../src/neura/main.py
