---
doc_id: decisions.0017-ticket-claim-ownership
title: 0017. Ticket Claim Ownership Lives in Neura DB (Linear is a Mirror)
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
human_summary: Agent ticket claims for the /mcp/agent-orchestrator surface are owned by Postgres (table
  agent_orchestrator.ticket_claim with a unique partial index on the active row per ticket). Linear is
  a mirror — Neura writes a comment on every claim event but Linear's assignee field is not the source
  of truth. Chosen for atomicity (Postgres CAS), heartbeat-driven auto-release, and the ability to support
  dead-agent reaping without Linear API rate limits.
machine_summary: ADR-0017. Claim state owned by Postgres schema agent_orchestrator, table ticket_claim.
  Single active claim enforced by `UNIQUE (linear_issue_id) WHERE released_at IS NULL`. Heartbeat extends
  `last_heartbeat_at`; reaper job releases claims whose heartbeat exceeds `claim_ttl_seconds`. Linear
  mirror via comment writeback only. Alternatives considered Linear-as-SoT (rejected, no CAS, rate-limit
  risk) and pure in-memory locks (rejected, lost on restart).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agent-orchestration
- mcp
- linear
related_docs:
  implements: []
  depends_on:
  - decisions.0005-postgres-with-rls-for-multitenancy
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.013-mcp-ticket-orchestration
  - decisions.0001-agent-workbench-mcp
disclosure_group: overview
source_paths:
  md: docs/decisions/0017-ticket-claim-ownership.md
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

# 0017. Ticket Claim Ownership Lives in Neura DB (Linear is a Mirror)

## Context

Project [013 — MCP Ticket Orchestration](../projects/013-mcp-ticket-orchestration/spec.md) introduces an atomic "agent claims this Linear ticket" primitive. Two designs were on the table:

- **Linear-as-source-of-truth:** claim = Linear assignee + a custom field `claimed_by_agent` + `claim_expires_at`. Pros: humans see claims natively; one less moving piece. Cons: Linear's GraphQL has no compare-and-swap, so two near-simultaneous claim attempts both succeed; Linear API rate limits cap heartbeat frequency; a "release stale claim" reaper has to traverse the API.
- **Neura-DB-as-source-of-truth:** claim = a row in `agent_orchestrator.ticket_claim` with a unique partial index enforcing one active row per ticket. Linear receives a *mirror* comment on each claim event via the existing per-user OAuth path. Pros: atomic via Postgres; heartbeats are cheap; reaper is a single SQL query. Cons: humans need to look in Neura (the kanban view) for live state — Linear comments are eventually-consistent.

The agents scattered across repos already auth into Neura with per-user MCP bearers (per [ADR-0004](0004-better-auth-and-per-user-tokens.md)). Claim semantics belong on the side that owns identity and state — Neura.

## Decision

Claim state is owned by Postgres. Linear is a mirror, updated via comment writeback only.

- §Decision 1 — Schema. New Postgres schema `agent_orchestrator`. Primary table `ticket_claim` with columns `id`, `tenant_id`, `linear_issue_id`, `claim_token` (uuid), `claimed_by_user_id`, `claimed_at`, `last_heartbeat_at`, `released_at` (nullable), `released_reason`, `claim_ttl_seconds` (default 1800). Single active claim enforced by `UNIQUE INDEX ON ticket_claim (linear_issue_id) WHERE released_at IS NULL`.
- §Decision 2 — Atomic claim path. `claim_ticket` executes `INSERT INTO ticket_claim (...) ON CONFLICT DO NOTHING RETURNING claim_token`. An empty result means another agent already holds the claim; the tool returns a `409`-equivalent error with the active claim's metadata. No application-level locks.
- §Decision 3 — Heartbeat + reaper. `heartbeat(claim_token)` sets `last_heartbeat_at = now()`. A reaper task (interval = 60s, runs in the API or worker process — to be decided in PR 4 of project 013) sets `released_at = now()`, `released_reason = 'heartbeat_timeout'` on rows where `last_heartbeat_at < now() - claim_ttl_seconds`.
- §Decision 4 — Linear mirror. On claim, release, and every `post_progress` call, the orchestrator writes a comment on the Linear ticket using the per-user OAuth token in `user_linear_tokens_repo`. The Linear assignee is not modified by claim semantics — assignment remains a human-managed signal.
- §Decision 5 — Workflow transitions. When the existing `linear_workflow_state_repo` registers a transition to a terminal-done state (e.g., `Done`, `Cancelled`), the orchestrator auto-releases the active claim with `released_reason = 'workflow_terminal'`.

## Consequences

**Positive**

- Atomic single-claim guarantee with zero application coordination.
- Heartbeat + reaper handles dead agents (crashed Claude Code session, lost network) without human intervention.
- Reaper is a single indexed UPDATE; no Linear API churn.
- The kanban view in project 013 reads a single source of truth.
- New agent identity model (one claim per ticket, claim_token *is* the identity) drops out for free.

**Negative**

- Humans looking only at Linear see comment activity but not live claim state until they open the Neura kanban.
- A schema migration is required (project 013, PR 1). The unique partial index must be created concurrently in production to avoid blocking writes (`CREATE UNIQUE INDEX CONCURRENTLY`).
- The orchestrator must hold a valid Linear OAuth token for the user issuing the claim; token-refresh failures degrade the mirror but do not block the claim itself (mirror_status flag surfaces the gap).

**Neutral**

- A future move to a different ticket tracker (Jira, GitHub Issues) is now a *mirror* change, not a state-ownership change.

## Alternatives

1. **Linear-as-source-of-truth (custom field).** Rejected — no CAS, rate-limit-bound heartbeats, reaper complexity.
2. **Redis-based distributed lock (`SETNX`).** Rejected — adds a dependency for a property Postgres already provides; lose audit trail.
3. **In-process asyncio locks.** Rejected — single-host only; doesn't survive restarts.
4. **No claim primitive (best-effort).** Rejected — the explicit motivating problem in project 013 is silent duplicate work.

## Implementation outline

1. Migration `037_agent_orchestrator.py` creates the schema, table, and the unique partial index (`CREATE UNIQUE INDEX CONCURRENTLY` for production safety).
2. `TicketClaimRepository.claim(linear_issue_id, user_id)` runs the `ON CONFLICT DO NOTHING RETURNING` query and returns either `(claim_token, claimed_at)` or `ClaimConflictError(active_claim_metadata)`.
3. `TicketClaimRepository.heartbeat(claim_token)` is a one-row UPDATE returning the new `last_heartbeat_at`; returns `ClaimReleasedError` if the row is already released.
4. Reaper is a coroutine scheduled by the existing background-task runner; same module hosts the workflow-terminal hook subscribed to `linear_workflow_state_repo` events.
5. Linear mirror is `post_claim_comment(claim_token, body_md)` in `linear_writer.py`; mirror failures are logged + counted, not raised.

## Open questions

- **Reaper host.** Project 013 PR 4 picks between API-process background task vs `neura-worker` cron.
- **`claim_ttl_seconds` default.** 1800s assumed in this ADR; revisit after one week of dogfood data.
