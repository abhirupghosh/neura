---
doc_id: decisions.0019-automation-run-is-a-chat
title: "0019. Automation Run = Chat"
section: decisions
type: adr
doc_kind: adr_madr
status: proposed
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-27'
last_updated: '2026-05-27'
last_reviewed_at: '2026-05-27'
review_due_at: '2026-08-25'
review_cadence: 90d
human_summary: Every AutomationRun is backed by a Chat row from creation. Tool calls, tool results, and assistant reasoning are persisted as real chat messages on that thread; the structured brief is a single assistant message with content_type='structured_brief' and a typed Pydantic-validated JSON payload. Follow-up replies to the brief use the existing chat agent and inherit the full run context for free — no replay, no reconstruction. Langfuse traces span the lifetime of the chat (run + all follow-ups) tagged with automation_id, kind, kind_version, run_id, scope, owner, fan_out_person_id, and phase. Alternatives — a separate AutomationRun trace table, or Langfuse-only with no DB persistence — were rejected because both forfeit follow-up continuity and reuse of chat infra.
machine_summary: ADR for project 014 (automations). Decision automation_runs.chat_id REFERENCES chats(id); chats.automation_run_id + chats.automation_id back-refs added (additive nullable). Worker creates Chat on pickup, writes tool_use/tool_result/assistant messages via existing ChatHandle to the linked thread. Final brief is one assistant message content_type='structured_brief' validated against Brief discriminated-union per (kind, kind_version). Langfuse trace=chat_id, tags={automation_id, automation_kind, kind_version, automation_run_id, scope, owner_user_id, fan_out_person_id, phase}. Follow-up chat reuses src/neura/agents/chat_agent.py with no new agent path; trace extends with phase='follow_up'. Rejected alternatives - separate automation_run_events table (forfeits continuation), Langfuse-only (hard dep, no DB SoR for replay), markdown-only briefs (no typed rendering).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- automations
- agents
- chats
- observability
related_docs:
  implements: []
  depends_on:
  - decisions.0007-langfuse-observability-and-chat-feedback
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.014-automations
  - decisions.0020-hybrid-automation-recipe-storage
disclosure_group: decisions
source_paths:
  md: docs/decisions/0019-automation-run-is-a-chat.md
  html: docs/decisions/0019-automation-run-is-a-chat.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-27'
  author: plan-skill
  change_type: created
  summary: ADR authored as part of /plan for project 014 (automations primitive).
  content_changed: true
  reviewers: []
  related_pr: null
order: 190
summary: Architecture decision — every AutomationRun is backed by a Chat row; tool calls and brief are real chat messages; follow-ups reuse the existing chat agent with inherited context.
---

# 0019. Automation Run = Chat

> **Companion HTML:** [0019-automation-run-is-a-chat.html](0019-automation-run-is-a-chat.html)

- Status: proposed
- Decision date: 2026-05-27
- Deciders: @abhirup
- Linear: [NEURA-611](https://linear.app/platform/issue/NEURA-611) (project 014 epic)
- Shipped surface: `src/neura/automations/runner.py`, `automation_runs.chat_id`, `chats.automation_run_id`

## Context

[Project 014](../projects/014-automations/spec.md) introduces the Automations primitive — scheduled, agent-driven workflows that produce a rich brief. The user-facing artifact is not a static document: the user must be able to **reply to a brief and continue the conversation with the same agent that produced it**, with the agent having full context of what gathering and reasoning happened during the run.

Three concrete needs shape the decision:

- **Continuity.** A reply to "yesterday's ship brief" should reach an agent that already knows which PRs were inspected, which GitHub-MCP queries were issued, and which authors were summarized. Reconstructing this from a stored brief artifact would be lossy and slow.
- **Inspectability.** Tool calls (e.g. "fetched 47 PRs from neura/main between 2026-05-26T00:00Z and 2026-05-27T00:00Z") are first-class evidence the user can audit when a brief looks wrong. They must be persisted as real, queryable records, not buried in a tracing-only log.
- **Reuse.** Neura already has chat persistence, an agent loop, tool-call rendering plumbing, Langfuse trace hooks per turn, memory store, and SSE streaming. Building a parallel "automation run" execution surface forfeits all of that and creates a long-term maintenance burden.

The naive alternative — a brief artifact in its own table plus a Langfuse-only trace — solves none of the three. The other alternative — a separate `automation_run_events` table modeled on `orchestrator_events` from [ADR-0011](0011-prd-to-pr-orchestrator-subprocess.md) — solves inspectability but forces us to either build a second chat-like UI on top or replay events through the chat agent at reply time (lossy + slow).

## Decision

**An `AutomationRun` is backed by a Chat row from creation.** The worker, on pickup, creates the Chat, links both ways (`automation_runs.chat_id`, `chats.automation_run_id`), and writes every agent step as a real message on that thread via the existing chat persistence layer. The final brief is a single assistant message with `content_type='structured_brief'` and a Pydantic-validated typed JSON payload. Replies to the brief route through the existing chat agent with no new code path.

### §1 — Schema link is bi-directional and additive

```sql
-- automation_runs has the primary link
ALTER TABLE automation_runs
    ADD COLUMN chat_id UUID REFERENCES chats(id);

-- chats gets nullable back-refs (additive, RLS-safe)
ALTER TABLE chats
    ADD COLUMN automation_run_id UUID REFERENCES automation_runs(id),
    ADD COLUMN automation_id     UUID REFERENCES automations(id),
    ADD COLUMN org_visible       BOOLEAN NOT NULL DEFAULT FALSE;
```

The back-ref columns let the frontend query "chats this user can see" with a single index hit, and let the chat agent know "this is an automation chat — surface the metadata pill and expand tool calls by default."

### §2 — Tool calls and tool results are real chat messages

The worker passes a `ChatHandle` into the `AutomationKind.run(ctx)` call. The handle's `write_tool_use` / `write_tool_result` / `write_assistant` methods are the same surface the regular chat agent uses. The agent loop inside the kind has no special path — it executes against the standard tool-call protocol, and persistence is automatic.

The two-way visibility means a user can scroll the thread and see: "model decided to call `github.list_pulls` with these params → result was 47 PRs → model decided to call `github.get_pull_diff` on the largest five → ..." This is auditable forensics for free.

### §3 — The brief is a single typed assistant message

The final agent message has `content_type='structured_brief'` and its `content_json` field is a Pydantic-validated `Brief` payload (a discriminated union of block types declared by the kind's `block_types` ClassVar). The frontend renders this message variant via the `BriefBlockRegistry` keyed by `(kind, kind_version, block_type)`. All other messages on the thread render through the regular chat renderers (assistant markdown, tool_use, tool_result).

Two-strike validation: if the agent's final message fails `Brief.model_validate`, the runner sends a corrective system message and retries once. Second failure coerces the markdown into a single `paragraph` block and marks the run `succeeded_with_fallback`.

### §4 — Follow-up replies reuse the existing chat agent

When a user replies on an automation chat, the standard chat-message ingress path (`POST /api/proxy/chats/{id}/messages`) fires the existing chat agent. Because the entire prior thread (tool calls included) is loaded as context per the regular chat flow, the agent has full visibility of what was gathered, reasoned, and emitted during the run. No replay, no special "automation continuation" code path.

Behavior delta for automation chats: the chat agent inherits the run's `tool_grants` by default (so a follow-up can still call GitHub MCP if it needs to dig deeper) but the user can switch the model from the UI on any turn. The `tool_grants.dollar_cap` resets per chat turn (i.e., is not shared with the run's original budget).

### §5 — Langfuse trace spans the chat, not the run

One Langfuse trace per chat. The trace is opened by the worker when the run starts; subsequent follow-up turns extend the same trace with new spans. Trace-level tags are stamped at creation: `automation_id`, `automation_kind`, `kind_version`, `automation_run_id`, `scope`, `owner_user_id`, `fan_out_person_id` (nullable), `phase` (initially `gathering`/`summarizing`/`emitting`; becomes `follow_up` for user replies).

This means a single Langfuse trace shows the full lifecycle: initial run, every tool call, the brief emission, and every follow-up turn — all under one queryable artifact.

### §6 — Org-wide chats use an `org_service_user` owner

Org-scope automation chats are owned by a special `org_service_user` (created in the same migration). Visibility for non-owner users is opened via `chats.org_visible=TRUE`. RLS policies on `chats` are updated to allow `SELECT` for users with `role >= member` when `org_visible=TRUE`. This keeps the existing per-user RLS posture intact for personal chats while granting read access to org briefs.

## Consequences

### Positive

- **Zero new UI surface.** Briefs render in the same chat thread the user already knows. Replies work out of the box.
- **Tool calls are first-class evidence.** A confused user can expand the tool-call entries to see exactly what the agent saw — and a future scoring/feedback system has structured data to score.
- **Langfuse spans the lifecycle.** One trace per chat means cross-run analytics, cost summation, and turn-level drill-down are all available from the existing observability stack.
- **Continuation cost is near zero.** Reusing the chat agent eliminates an entire parallel execution path. The only new code is the worker bootstrapping the Chat row and the typed-brief message variant.
- **Replayability without a separate event table.** The chat-messages table already persists every step; ADR-0011's `orchestrator_events` pattern isn't needed.

### Negative

- **Chat-table heterogeneity.** `chats` now serves both human-initiated and machine-initiated threads, plus org-visible variants. Queries that want "personal chats only" must filter `automation_run_id IS NULL`. Acceptable — the additive columns + indexes make this cheap.
- **RLS surface gets more cases.** `org_visible=TRUE` rows need a new policy branch. Tested via the existing RLS test pattern (`tests/test_chat_rls.py`-style).
- **Frontend chat renderer takes on a new message variant.** The `structured_brief` content type needs registry routing. Worth it — replaces the alternative of building a whole brief-detail page.
- **Tool-call noise.** Automation chats have noisy threads (one tool call per agent step). The UX mitigation is the expand-by-default-for-automation-chats toggle. Some users may still find it loud. Track usage data after phase 2.

### Neutral

- The same pattern is reusable for any future "agent run with rendered output" — e.g., a PRD-to-PR orchestrator run could itself be a Chat with the PR draft as the structured-brief message. Not in scope for this ADR, but worth knowing.

## Alternatives considered

1. **Separate `automation_run_events` table modeled on `orchestrator_events` (ADR-0011).** Considered. Solves inspectability and replayability but forces a parallel agent execution path and forfeits follow-up continuity. Continuation would require replaying events into the chat agent at reply time — lossy, slow, complex.
2. **Langfuse-only, no DB persistence of tool calls.** Considered. Cleanest schema but makes Langfuse a hard dependency for the follow-up to work (no Langfuse, no replay). Also subjects the user to Langfuse retention windows. Rejected as fragile.
3. **Markdown-only briefs in a dedicated `briefs` table.** Considered. Simplest data model but kills typed rendering, structured analytics on briefs, and the per-kind block extensibility that [ADR-0020](0020-hybrid-automation-recipe-storage.md) requires.

## Implementation outline

1. Alembic migration `041_automations.py` adds the columns and indexes per §1, creates the `org_service_user` row, and extends the RLS policy on `chats` (the `conversations` table in this codebase — see migration header for the naming note) per §6.
2. `src/neura/automations/runner.py` instantiates a `ChatHandle` against the new Chat row on worker pickup and passes it into `AutomationKind.run(ctx)`.
3. `src/neura/automations/types.py` defines `Brief` as a Pydantic discriminated-union; per-kind union members come from the kind's `block_types` ClassVar (registered in `BLOCK_REGISTRY`).
4. `frontend/src/components/chat/message-renderers/structured_brief.tsx` routes the new content type to the `BriefBlockRegistry`.
5. `src/neura/observability/langfuse.py` extends the trace-tag set with the seven automation tags; `phase` is mutated by the runner at macro-step boundaries.
6. Tests: `tests/test_automation_runner.py` (chat creation on pickup), `tests/test_automation_chat_continuation.py` (reply continues with full context), `tests/test_chat_rls.py` (org_visible read paths).

## Open questions

- Whether to expose a "rerun this brief with different inputs" action that creates a *new* chat (clean) vs forks the existing one (continuity). Leaning new-chat for clarity, but defer until users ask.
- Whether to attach Langfuse user-feedback scores at the chat level or the run level. Default: chat level (so follow-up feedback rolls up to the original run via trace correlation). Revisit after phase 2.
