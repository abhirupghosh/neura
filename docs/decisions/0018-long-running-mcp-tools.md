---
doc_id: decisions.0018-long-running-mcp-tools
title: 0018. Long-Running MCP Tools via Streamable HTTP Chunked Keep-Alives
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-26'
last_updated: '2026-05-26'
last_reviewed_at: '2026-05-26'
review_due_at: '2026-08-26'
review_cadence: 90d
human_summary: Some MCP tools (notably ask_user_question in project 013) must block indefinitely while
  waiting for a human action. To survive Cloudflare + Railway intermediaries that close idle HTTP connections,
  the server emits a chunked keep-alive event every 30 seconds. The MCP server's `instructions` field
  explicitly tells agents the call will not time out — do not poll, do not loop. A short-poll fallback
  (ask_user_question returns question_id; agent calls wait_for_answer repeatedly) is wired but only used
  if a deployed proxy refuses to keep long connections open.
machine_summary: ADR-0018. Long-running MCP tools (ask_user_question, wait_for_answer) use Streamable
  HTTP chunked keep-alives at 30s cadence (configurable via `MCP_KEEPALIVE_INTERVAL_SECONDS`) emitting
  an MCP progress notification with no payload. Falls back to short-poll mode (question_id + wait_for_answer)
  if `MCP_LONG_POLL_DISABLED=true`. Cancellation honors client disconnect via FastAPI request.is_disconnected().
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- mcp
- agent-orchestration
related_docs:
  implements: []
  depends_on:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.013-mcp-ticket-orchestration
disclosure_group: overview
source_paths:
  md: docs/decisions/0018-long-running-mcp-tools.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - user-confirmed decision (2026-05-26 conversation)
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-05-26'
  author: plan-skill
  change_type: created
  summary: Proposed during /plan for project 013 (MCP Ticket Orchestration).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-26'
  author: agent
  change_type: updated
  summary: Status promoted to accepted after NEU-5 implementation.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# 0018. Long-Running MCP Tools via Streamable HTTP Chunked Keep-Alives

## Context

Project [013 — MCP Ticket Orchestration](../projects/013-mcp-ticket-orchestration/spec.md) introduces `ask_user_question`, an MCP tool that blocks the calling agent until a human submits an answer via a Slack Block Kit modal. There is no upper bound on wait time — humans may answer in 30 seconds or 8 hours.

[ADR-0003](0003-mcp-transport-streamable-http.md) commits Neura's hosted MCP servers to Streamable HTTP. The transport supports long-running tool calls in principle, but the deployed network path has two real timeouts:

- **Cloudflare** closes idle HTTP connections at the edge (default ~100s).
- **Railway** terminates long-idle HTTP requests around 5 minutes.

Both will sever a naïve blocking handler. The MCP client (Claude Code, Codex CLI, custom) also enforces its own timeout if it sees no bytes — Claude Code defaults to 60s of silence before assuming the tool is hung.

Two viable patterns:

1. **Keep-alive chunks.** The server emits a small chunked event every N seconds (MCP progress notification, no payload). Intermediaries see traffic; both ends stay open. Pro: agent code stays simple (`result = await tool(...)`). Con: requires the runtime + intermediaries to support chunked transfer.
2. **Short-poll.** `ask_user_question` returns immediately with a `question_id`; the agent re-invokes `wait_for_answer(question_id)` repeatedly with a bounded timeout each call. Pro: no special intermediary support. Con: agent control flow is more complex; the contract has to teach every agent to call the second tool.

We pick keep-alives as primary and ship short-poll as a fallback gated by an env flag, so we can flip without a code change if a network path turns hostile.

## Decision

`ask_user_question` and `wait_for_answer` use Streamable HTTP chunked keep-alives. A short-poll fallback exists but is off by default.

- §Decision 1 — Primary mode. `ask_user_question(...)` opens a Streamable HTTP response and emits an MCP progress notification every `MCP_KEEPALIVE_INTERVAL_SECONDS` (default 30). The notification's `params.progress` increments; no payload. When the human submits, the server emits the final tool result and closes the response.
- §Decision 2 — Cancellation. The server polls `request.is_disconnected()` on each keep-alive tick. On disconnect, the corresponding `ticket_question` row is marked `released_at = now(), released_reason = 'client_disconnect'`. The waiter coroutine exits cleanly.
- §Decision 3 — Fallback mode. Setting env `MCP_LONG_POLL_DISABLED=true` switches the server: `ask_user_question` returns immediately with `{"question_id": ..., "wait_with": "wait_for_answer"}`. The agent must then call `wait_for_answer(question_id, max_wait_seconds=N)` repeatedly. `wait_for_answer` itself still uses keep-alives within a bounded window per call.
- §Decision 4 — Agent contract. The MCP server's `instructions` field carries the following block verbatim, marked as REQUIRED reading:

  > `ask_user_question` is a synchronous, indefinite-blocking call. It will NOT time out. Wait for the human response — do NOT poll, do NOT retry, do NOT loop. The MCP transport keeps the connection alive via periodic progress notifications; intermediate silence is normal and expected, not a signal of failure. Only invoke when you genuinely cannot proceed without clarification (ambiguous scope, missing credentials, design choices that affect direction). Treat the returned answer as authoritative human input.

- §Decision 5 — Observability. Every keep-alive emission and every cancellation is a span event on the Langfuse trace that wraps the tool call.

## Consequences

**Positive**

- Agent code is simple: `answer = await mcp.ask_user_question(...)`.
- Cancellation is automatic on agent crash (TCP close).
- The pattern generalizes — any future long-running tool (e.g., a future `wait_for_deployment`) reuses the same keep-alive machinery.

**Negative**

- Cloudflare / Railway edge behavior must be validated under real load. Project 013 PR 4 includes an explicit E2E "block for 30 minutes" assertion.
- Keep-alive frequency is a balance: too sparse and intermediaries close; too dense and we burn HTTP bytes. 30s is a starting point.
- Some MCP clients in the wild may not implement progress notifications. The fallback exists for that case.

**Neutral**

- The MCP spec already permits progress notifications. We are using a standard feature in a standard way.

## Alternatives

1. **Pure short-poll only.** Rejected as primary — moves complexity into every agent and worsens the `ask_user_question` ergonomics.
2. **WebSocket transport.** Rejected — ADR-0003 already locked Streamable HTTP. Reopening that would scope-explode.
3. **Server-Sent Events.** Rejected — same family as Streamable HTTP but with worse browser-tooling support and a separate transport stack.
4. **Push-via-webhook to agent (reverse channel).** Rejected — agents are scattered behind NAT; there is no general inbound channel.

## Implementation outline

1. New helper `src/neura/agent_orchestrator/keepalive.py` exposes `await_with_keepalive(awaitable, *, send_progress, interval_seconds)` that runs the awaitable while emitting progress on a timer until it resolves.
2. `ask_user_question` MCP tool wraps `asyncio.Event`-style waiter on the `ticket_question` row with `await_with_keepalive`.
3. Slack interactivity webhook (`/webhooks/slack/interactivity`) sets the event when the human submits the modal.
4. Env config: `MCP_KEEPALIVE_INTERVAL_SECONDS` (default 30), `MCP_LONG_POLL_DISABLED` (default false).
5. PR 4 of project 013 ships this together with `ask_user_question` + the Slack interactivity endpoint; PR 4's E2E gate includes an explicit 30-minute block-and-wake test.

## Open questions

- **Keep-alive cadence under Railway's WebSocket / HTTP timeout policy.** The 30s default is conservative; data may justify 60s. Revisit after PR 4 ships.
- **Resume-after-disconnect.** If an agent disconnects and reconnects, should it be able to re-bind to the same `question_id` via `wait_for_answer`? Default answer in this ADR is "yes, the fallback tool supports this even when long-poll is enabled." Confirm in PR 4 design review.
