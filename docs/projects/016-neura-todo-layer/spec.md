---
doc_id: projects.016-neura-todo-layer
title: "016 — Neura To-Do Layer"
section: projects
type: spec
doc_kind: project_spec
status: exploring
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-29'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-29'
review_due_at: '2026-06-28'
review_cadence: 30d
human_summary: Per-user to-do layer in Neura that captures commitments from Slack @mention threads (and manual entry), models each as an event-sourced commitment (todos projection + append-only todo_events log + todo_sources + todo_priority_factors + todo_links), confirms over Slack, and surfaces a daily brief. The brief rides the existing Automations primitive (project 014) as a TodoDailyBrief kind, delivered both in-app (run-is-a-chat, reply-to-act) and as a Slack DM with action buttons. Evolves toward an organizational PA. v1 wedge is the founder as user zero.
machine_summary: "To-do data model: todos(id, owner_user_id FK users, title, notes, status(suggested|active|snoozed|done|dismissed CHECK), due_at, due_is_inferred, defer_until, priority_score, confidence, parent_todo_id, project_id, created_at, updated_at, completed_at, completed_by); todo_events(id, todo_id, seq, kind, actor(user|neura|system), actor_user_id, payload jsonb, occurred_at) append-only source-of-truth; todo_sources(id, todo_id, source_type(slack|notion|linear|manual|gmail|calendar), source_ref, raw_excerpt owner-scoped, captured_via, captured_at) many-per-todo for multi-source merge; todo_priority_factors(id, todo_id, factor_type, value, weight, observed_at) recomputable urgency x importance, deadline computed at read time; todo_links(id, todo_id, relation, target_type, target_ref) commitment graph; todo_tags/todo_tag_links/todo_projects deferred. v1 migration 051 ships 4 tables. Capture: Slack @mention event flow (neura/flows) -> conversations.replies -> gateway chat model (GPT-6 Luna) structured extraction -> todos(status=suggested) + todo_events(inferred) + todo_sources(slack), confirm-everything loop via Block Kit /slack/interactivity. Identity: user_identity_links (migration 042, provider=slack) resolves Slack user -> Neura user. Brief: TodoDailyBrief AutomationKind (project 014) scope=user (or org+fan_out via user_identity_links), block_types todo_open_list/todo_overdue/todo_captured_today; delivered in-app chat (run=chat, NL reply-to-act with to-do MCP tool grants) + Slack DM with Done/Snooze/Open buttons. Models follow house style (Literal+CHECK not ENUM, stringified UUID, JSONB->dict, Decimal). Hybrid table+log, NOT full CQRS."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- todos
- automations
- slack
- mcp
- frontend
related_docs:
  implements: []
  depends_on:
  - projects.014-automations
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.002-agent-workbench
  - projects.015-background-coding-harness
disclosure_group: overview
source_paths:
  md: docs/projects/016-neura-todo-layer/spec.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - office-hours design doc 2026-05-29 (abhirup, feat/todo-lists)
  - rebase impact analysis onto PR 240 / project 014 automations
  review_required_fields:
  - owners
  - systems
  - related_docs
  - governed_by
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: To-do extraction now runs on GPT-6 Luna via the Vercel AI Gateway (ADR-0029).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-29'
  author: office-hours + rebase-impact
  change_type: created
  summary: Authored from the approved /office-hours design after rebasing feat/todo-lists onto PR 240; folds the Automations primitive (014) in as the brief/scheduling substrate.
  content_changed: true
  reviewers: []
  related_pr: null
order: 16
summary: Per-user to-do layer — event-sourced commitment schema, Slack @mention capture, confirm-everything loop, brief delivered via the Automations primitive (in-app run-is-a-chat + Slack DM). Wedge is the founder as user zero. Evolves toward an org PA.
---

# 016 — Neura To-Do Layer

> **Depends on:** [014 — Automations Primitive](../014-automations/spec.md) (brief delivery, scheduling, per-user fan-out, identity links)
> **Governing ADRs:** none yet — Open Question proposes ADR-0023 (event-sourced commitment model). Reuses [0019 — Run = Chat](../../decisions/0019-automation-run-is-a-chat.md) for the brief.
> **Source design:** `/office-hours` design doc (`~/.gstack/projects/abhirupghosh-neura/abhirup-feat-todo-lists-design-20260529-082210.md`, 9/10 reviewed, 2026-05-29)
> **Linear epic:** TBD

## Problem

Commitments get made at Neura all day — in Slack threads, in meetings, in passing — and nothing reliably catches them. People run on memory. Balls drop silently, and nobody notices until something breaks, at real cost in time and trust. There is no per-person system; the status quo is "memory / hope." The opportunity (a clear, unfilled gap) is also the risk to verify (a gap nobody fills can mean low pain — see the validation Assignment).

The narrow, concrete promise of v1: **never silently drop a commitment.**

## Goal

A per-user to-do layer inside Neura that captures commitments from Slack @mention threads (and manual entry), models each as a commitment with full history, confirms ambiguous ones over Slack, and resurfaces open ones in a daily brief the user can act on by replying. It is seated to grow — without schema rewrites — into an organizational PA: multi-source capture, recomputable urgency × importance priority, attachments, sub-tasks, promote-to-Linear, and eventually Neura *doing* the to-do.

v1 success is behavioral, not feature-completeness: **user zero (the founder) captures from @mention threads and checks/acts on the list daily for seven consecutive days.**

## Non-goals

- **Org-wide rollout in v1.** User zero is the founder; the workflow is proven on the highest-context person before generalizing. Validate with a second user before building multi-source ingestion.
- **Passive / surveillance inference.** v1 only acts on an **explicit** @mention trigger pointed at one thread. No background reading of all channels.
- **Auto-create without confirmation.** v1 confirms every inferred to-do. The confidence tiers (auto-create ≥0.8 / suggest 0.4–0.8 / drop <0.4) are a post-validation tuning layer, deferred until real data exists and extraction is trusted.
- **Full CQRS / event-sourcing machinery.** Hybrid table + append-only log, mirroring the in-tree `code_session` + `code_session_events` pattern. No separate write store, no projection bus.
- **Forking super-productivity.** It is Angular + local-first (the opposite of server-side org inference). Borrow its vocabulary (tasks / sub-tasks / tags / projects / scheduling) and UX; do not adopt its codebase or architecture.
- **Re-building scheduling, delivery, identity, or the act-on-it loop.** The Automations primitive (project 014) already provides cron → tick → Redis → worker, per-user fan-out, `user_identity_links`, brief rendering, and run-is-a-chat reply-to-act. The to-do brief is an `AutomationKind`, not new infrastructure.
- **Notion / Linear / Gmail / Calendar as v1 sources.** The `meeting_brief` and `notion_daily_digest` automation kinds already exist; a future Notion to-do source extends them rather than building fresh ingestion.

## Locked design decisions

| Decision | Choice | Source |
|---|---|---|
| Wedge | Infer to-dos from Slack @mention threads + confirm-everything loop | office-hours D4 |
| User zero | The founder / overloaded lead; dogfooded daily | office-hours D3 |
| Data model | Event-sourced commitment: `todos` projection + append-only `todo_events` log (table + log, NOT CQRS) | office-hours D5/D6 |
| v1 UI ambition | Build the spine + wedge now; full super-productivity-grade UI is a documented, sequenced roadmap | office-hours D6 ("C now, spec B's UI") |
| Privacy | Owner-only, enforced at the repository layer from day one | office-hours constraint |
| Priority | Inferred urgency × importance score; v1 populates only deadline-proximity, computed at read time | office-hours |
| Brief delivery | **In-app chat (run-is-a-chat) AND Slack DM with action buttons, both in v1** | rebase decision (user) |
| Brief/scheduler substrate | Reuse Automations primitive (014); to-do brief is a `TodoDailyBrief` AutomationKind | rebase impact |
| Slack ↔ Neura identity | Reuse `user_identity_links` (migration 042, `provider='slack'`) | rebase impact |
| Migration number | `051_todo_layer` (latest on main is `050_code_session`) | rebase impact |

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Data | `todos`, `todo_events`, `todo_sources`, `todo_priority_factors` (deadline factor) tables; Alembic `051_todo_layer.py`. `todo_links`, `todo_tags`, `todo_tag_links`, `todo_projects` deferred to later additive migrations. | `src/neura/db/models/todo.py`, `src/neura/db/repositories/todo_repo.py`, `src/neura/db/migrations/versions/051_todo_layer.py` |
| Backend — capture | Slack @mention event handler extends the existing mention flow → `conversations.replies` thread fetch → gateway chat model (GPT-6 Luna) structured extraction → `todos(status=suggested)` + `todo_events(inferred)` + `todo_sources(slack)`. Slack identity resolved via `user_identity_links`. | `src/neura/flows/`, `src/neura/agents/`, `src/neura/slack/` |
| Backend — confirm | `POST /slack/interactivity` Block Kit callback (Add / Edit due / Dismiss) with Slack signature verification; appends `todo_events(confirmed\|edited\|dismissed)` in one transaction with the projection update. | `src/neura/server/routes/`, `src/neura/slack/` |
| Backend — MCP | To-do write tools (create / complete / snooze / set-due / list) on a hosted MCP surface, owner-scoped; these double as the brief-reply agent's tool grants. | `src/neura/` (MCP host, per project 002 conventions) |
| Backend — brief | `TodoDailyBrief` AutomationKind: `block_types` = `todo_open_list`, `todo_overdue`, `todo_captured_today`; `scope='user'` (or `org` + fan-out via `user_identity_links`); default schedule daily, user-set local time (Slack-profile tz). | `src/neura/automations/kinds/todo_daily_brief.py` |
| Backend — Slack delivery | Thin renderer over existing `md_to_slack()` / Block Kit → DM the brief with Done / Snooze / Open buttons. Built reusably as a step toward 014's deferred generic Slack delivery. | `src/neura/slack/`, `src/neura/automations/` |
| Frontend | Web to-do list (list + due dates + source backlinks) in the Neura dashboard; brief blocks registered in the `BriefBlockRegistry` (014) so the in-app brief renders as cards with reply-to-act. | `frontend/src/app/`, `frontend/src/components/brief/kinds/todo_daily_brief/` |
| Ops | No new service — reuses the `neura-worker` + Railway-cron tick from 014. Migration ships through normal CI → deploy. | (reuses 014 ops) |

## The schema (the "aha")

Current state is a fast-read table; the append-only log is the source of truth for history, audit, and re-derivation. No CQRS bus — a table + a log, the same pattern `code_session` + `code_session_events` (project 015) already establish in-tree.

> This block is the full **target** schema. The v1 migration ships only the four tables noted under "v1 migration scope". Do not copy this block verbatim into the first Alembic migration.

```
todos                       -- current-state projection (what reads hit)
  id, owner_user_id->users, title, notes,
  status (suggested|active|snoozed|done|dismissed),   -- 'confirmed' folds into 'active'
  due_at, due_is_inferred, defer_until,
  priority_score (computed at read time), confidence (for inferred),
  parent_todo_id->todos (sub-tasks; deferred), project_id->todo_projects (deferred, nullable),
  created_at, updated_at, completed_at, completed_by

todo_events                 -- APPEND-ONLY log = source of truth
  id, todo_id->todos, seq, kind, actor(user|neura|system),
  actor_user_id, payload jsonb, occurred_at
  -- kinds: captured, inferred, confirmed, edited, due_set, reprioritized,
  --        snoozed, factor_observed, attachment_added,
  --        promoted_to_linear, action_taken, completed, dismissed

todo_sources                -- MANY per todo -> multi-source merge + dedup (dedup deferred)
  id, todo_id->todos, source_type(slack|notion|linear|manual|gmail|calendar),
  source_ref (deep link), raw_excerpt (owner-scoped), captured_via, captured_at

todo_priority_factors       -- urgency x importance inputs (recomputable)
  id, todo_id->todos, factor_type, value, weight, observed_at
  -- v1 populates only deadline_proximity; add requester_seniority,
  --    explicit_urgency, blocking_others later WITHOUT migration

todo_links                  -- the commitment graph (deferred)
  id, todo_id->todos, relation(blocks|depends_on|attachment|requester|
       watcher|promoted_to_linear), target_type(todo|user|artifact), target_ref

todo_tags / todo_tag_links / todo_projects   -- super-productivity vocabulary (deferred)
```

**v1 migration scope:** four tables only — `todos`, `todo_events`, `todo_sources`, `todo_priority_factors` (deadline factor). `source_type`/`kind`/`relation` are **text + CHECK** columns, not Postgres ENUM (house style — additive values are a one-line constraint swap, not `ALTER TYPE`). Attachments are `todo_links(relation='attachment')`, not a separate table.

Why it is the aha and not just more tables:
- **Multi-source merge / dedup:** the same commitment from Slack *and* a Notion minute = two `todo_sources` rows on one `todos`. Provenance never lost; this is the dedup key when future sources land. (No dedup algorithm ships in v1 — single source.)
- **Recomputable priority:** `priority_score` is a read-time fold over `todo_priority_factors`. Ship deadline-only now; a smarter urgency × importance model later reads more factors and re-derives — never overwriting historical rows. Deadline-proximity is time-dependent, so it is computed at read time, not stored stale.
- **Confidence + audit:** an inferred to-do is `status=suggested` + `todo_events(inferred, confidence)`; the Slack confirm appends `todo_events(confirmed, actor=user)`. "Why does Neura think this?" = replay the log.
- **PA endgame:** when Neura *does* the task (drafts the reply, opens the Linear issue), that is `todo_events(action_taken, actor=neura)`. `completed_by` is set from the `completed`/`dismissed` event actor; `completed_at = occurred_at`.
- **Atomicity:** every mutation writes the `todo_events` row and updates the `todos` projection in a single asyncpg transaction. Log and projection never drift.

## Capture flow (@mention)

1. Slack mention event → existing `neura/flows/` mention handler (the same event surface the coding harness's Slack trigger uses).
2. Fetch the thread via `conversations.replies`.
3. Pass thread text to GPT-6 Luna via the Vercel AI Gateway with a structured-output extraction prompt → `[{title, owner_hint, due_hint, confidence, source_excerpt}]`.
4. Each item → `todos(status=suggested)` + `todo_events(inferred)` + `todo_sources(slack)`.
5. Resolve the Slack user to a Neura `users` row via `user_identity_links` (`provider='slack'`). Unresolved owners are dropped, not guessed.
6. **Confirm-everything:** Block Kit DM with Add / Edit due / Dismiss. A `suggested` row with no response in 7 days auto-`dismissed` (`todo_events(dismissed, actor=system)`).

Capture is a **Slack event flow**, deliberately separate from the Automations primitive (which is cron/manual only — webhook triggers are a 014 non-goal). Capture is a flow; the brief is an automation.

## Brief = Automation (project 014 synergy)

The morning brief is a `TodoDailyBrief` AutomationKind, not bespoke infrastructure:

- **Scheduling/delivery:** Railway-cron → `POST /automations/tick` → Redis `automations:queue` → `neura-worker` (all built).
- **Run-is-a-chat:** each brief is a Chat. **In-app** the user replies in natural language ("snooze #2 to Friday, done #1") and the chat agent — granted the to-do MCP write tools — executes. The PA act-on-it loop is free.
- **Slack DM (v1, user's call):** a thin Block Kit renderer DMs the brief with Done / Snooze / Open-in-Neura buttons hitting `/slack/interactivity`. Full natural-language reply-to-act stays in-app for v1; Slack gets read + button actions. Built reusably toward 014's deferred generic Slack delivery.
- **Per-user fan-out:** `scope='user'` per founder now; org-scope + fan-out per attendee (via `user_identity_links`) is the same mechanism `meeting_brief` already uses.

## UI roadmap (the deferred "B")

Documented so nothing is lost; sequenced, additive, never a migration:

1. Sub-tasks + tags + source backlinks (`todo_links`, `todo_tags`).
2. Scheduling / timeboxing.
3. Time-tracking + focus/pomodoro.
4. Projects / grouping + saved views (`todo_projects`).
5. Promote-to-Linear (one-click, bidirectional backlink via Linear MCP; `todo_events(promoted_to_linear)`).
6. Additional sources: Notion meeting-minute extraction (extend `meeting_brief`), Linear assignment mirror-in, Gmail / Calendar.
7. PA actions: Neura drafts the reply / opens the ticket / books the slot (`todo_events(action_taken)`).

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | Capture flow, MCP tools, brief kind, and Slack delivery are all `asyncio`; the brief runs on the async `neura-worker`. |
| Tenant isolation | `todos.owner_user_id` gates every read/write at the repository layer; source excerpts are owner-only (premise #5). Brief chats follow 014's chat-visibility model. |
| Observability | Brief runs inherit 014's per-chat Langfuse trace + tags; capture/extraction emits a span. `todo_events` is itself a full audit trail. |
| Reversibility | Migration `051` is reversible. The append-only log means no destructive overwrites; bad inferences are dismissed, not deleted. |
| ADR cited | Reuses [ADR-0019](../../decisions/0019-automation-run-is-a-chat.md) (Run = Chat) for the brief. Open Question proposes ADR-0023 for the event-sourced commitment model. |
| Trust boundary | `/slack/interactivity` verifies Slack signatures; MCP write tools require a per-user bearer (project 002 posture). |
| Idempotency | Capture dedups on `(source_ref)` within a thread; `todo_events.seq` orders the log; re-running extraction on the same thread is a no-op for already-captured items. |

## Tests / verification

| Gate | How |
|---|---|
| Unit — repo + projection | `uv run pytest tests/test_todo_repo.py` — event-write + projection update in one txn; `completed_by` rule; read-time priority + snooze-elapsed-as-active. |
| Unit — extraction | `uv run pytest tests/test_todo_capture.py` — fixture thread → structured items; owner resolution via `user_identity_links`; unresolved-drop. |
| Unit — brief kind | `uv run pytest tests/test_todo_daily_brief.py` — fixture to-dos → Brief blocks; deterministic with `respx`. |
| Integration — confirm loop | `uv run pytest tests/test_todo_confirm_flow.py` — Block Kit callback → `confirmed`/`dismissed` event; 7-day TTL auto-dismiss. |
| Integration — brief delivery | `uv run pytest tests/test_todo_brief_delivery.py` — in-app chat brief renders; Slack DM renders with buttons. |
| Ops | `uv run neura docs check --format json` passes; migration `051` up/down clean. |

## Exit criteria

- [ ] Alembic migration `051_todo_layer` (4 tables) lands on `main` with a clean downgrade.
- [ ] Slack @mention on a thread produces confirm-everything Block Kit prompts; confirmed items persist as `todos` + `todo_events` + `todo_sources`.
- [ ] `TodoDailyBrief` AutomationKind runs daily and delivers a brief **in-app** (reply-to-act works) **and** as a **Slack DM** with Done / Snooze / Open buttons.
- [ ] Web to-do list renders the owner's open items with due dates + source backlinks.
- [ ] **Validation:** user zero captures from @mentions and checks/acts on the list daily for **7 consecutive days** without prompting.
- [ ] ADR-0023 (event-sourced commitment model) authored and accepted, or the decision recorded inline with rationale.
- [ ] Encyclopedia entries for the four v1 tables; this spec linked from a Linear epic.

## Open questions

1. **Day-one extraction quality** on @mention threads — the top risk. Mitigated by user-zero dogfooding + confirm-everything, but needs the eval set of real threads (from the Assignment) before it is trusted.
2. **Does the founder's workflow generalize?** User zero is the highest-context person; validate with a second user before building multi-source ingestion.
3. **Named dropped-ball incident** — surfaced by the validation Assignment (3-day manual capture log), not yet recorded here.
4. **ADR for the event-sourced commitment model** — author ADR-0023 so `related_docs.governed_by` is populated (currently empty).
5. **Slack reply-to-act parity** — v1 Slack is read + buttons; full natural-language reply-to-act over Slack (vs in-app) is deferred. Confirm that is acceptable for user zero.
6. **Opt-in UX for cadence** — where the user sets the morning-brief time and per-reminder opt-ins (Slack Home tab vs web settings).

## The Assignment (validation, before code)

Before any implementation: run a **3-working-day manual capture log**. The instant you make or receive a commitment in Slack or a meeting, write it into a single scratch note with what it is, who it is for, and the source link. On day three, count how many you captured and how many you would have dropped without the note. That count is the demand evidence, the named incidents (Open Question #3), and the @mention-extractor eval set, all at once. Near zero → shrink scope. Large → the thesis is validated for free.

## References

- Source design: `/office-hours` design doc (`~/.gstack/projects/abhirupghosh-neura/abhirup-feat-todo-lists-design-20260529-082210.md`).
- Depends on: [014 — Automations Primitive](../014-automations/spec.md) — brief delivery, scheduling, fan-out, `user_identity_links`.
- ADR (reused): [0019 — Run = Chat](../../decisions/0019-automation-run-is-a-chat.md).
- Related: [002 — Agent Workbench](../002-agent-workbench/spec.md) (hosted MCP conventions for the to-do write tools); [015 — Background Coding Harness](../015-background-coding-harness/spec.md) (`code_session` + `code_session_events` is the projection + event-log precedent this schema mirrors).
- External (vocabulary reference, do not fork): super-productivity (MIT, Angular, local-first).

## Changelog

| Date | Author | Kind | Summary | Content changed | Reviewers |
|---|---|---|---|---|---|
| 2026-05-29 | office-hours + rebase-impact | created | Authored from the approved /office-hours design after rebasing onto PR 240; folds the Automations primitive (014) in as the brief/scheduling substrate. | true |  |
