---
doc_id: projects.013-mcp-ticket-orchestration
title: 013. MCP Ticket Orchestration (Claim, Progress, Ask-User, Kanban)
section: projects
type: spec
doc_kind: project_spec
status: shipped
sync_mode: manual
owners:
  - team: platform
created_at: '2026-05-26'
last_updated: '2026-05-26'
last_reviewed_at: '2026-05-26'
review_due_at: '2026-08-26'
review_cadence: 90d
human_summary: Developer-facing MCP layer that turns Linear tickets into an agent-orchestration substrate. Scattered Claude Code + Codex agents call Neura MCP to atomically claim a ticket, post progress (fanned-out to Linear comments + Slack DM to the assignee), upload evidence, ask blocking clarification questions of humans via Slack, and record ticket-scoped memory. A kanban view renders project- and parent-issue-scoped boards for humans.
machine_summary: "New hosted FastMCP server POST /mcp/agent-orchestrator under src/neura/agent_orchestrator/. Postgres schema agent_orchestrator with tables ticket_claim (unique partial index where released_at IS NULL), ticket_repos, ticket_progress, ticket_question, ticket_learning. Tools: claim_ticket, release_claim, heartbeat, post_progress, ask_user_question (indefinite-blocking via Streamable HTTP chunked keep-alives), record_ticket_learning, search_ticket_learnings, link_ticket_repo, get_kanban_board, list_active_claims. Linear comment + Slack DM fan-out on post_progress; Slack interactivity webhook /webhooks/slack/interactivity closes ask_user_question loop. Frontend boards at /projects/[id]/board and /tickets/[id]/board."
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
  - slack
  - kanban
related_docs:
  implements: []
  depends_on:
    - projects.002-agent-workbench
  governed_by:
    - decisions.0017-ticket-claim-ownership
    - decisions.0018-long-running-mcp-tools
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
    - architecture.tasks-linear-sync-stacked-prs
    - architecture.mcp-transport
    - decisions.0001-agent-workbench-mcp
    - decisions.0003-mcp-transport-streamable-http
    - decisions.0004-better-auth-and-per-user-tokens
disclosure_group: overview
source_paths:
  md: docs/projects/013-mcp-ticket-orchestration/spec.md
  html: docs/projects/013-mcp-ticket-orchestration/spec.html
metadata_quality:
  state: needs_human_review
  inferred_from:
    - user-confirmed architecture forks (2026-05-26 conversation)
  review_required_fields: []
changelog:
  - date: '2026-05-26'
    author: plan-skill
    change_type: created
    summary: Initial spec authored after user locked the three architecture forks (claim state in Neura DB, no per-agent identity, two-layer memory).
    content_changed: true
    reviewers: []
    related_pr: null
  - date: '2026-05-26'
    author: backend-agent
    change_type: updated
    summary: NEU-6 (Phase 5) shipped — kanban API, Next.js board pages, architecture doc, encyclopedia update. Status flipped to shipped; reaper + reminder feature flags documented as part of go-live.
    content_changed: true
    reviewers: []
    related_pr: null
order: 13
summary: Developer-facing MCP layer that turns Linear tickets into an orchestration substrate — atomic claim, progress fan-out, indefinite-blocking ask_user_question via Slack, ticket-scoped memory, project + sub-issue kanban.
---

# 013. MCP Ticket Orchestration (Claim, Progress, Ask-User, Kanban)

> **Companion HTML:** [spec.html](spec.html)

## Problem

Scattered Claude Code + Codex sessions across multiple repos can already (since project [002 — Agent Workbench](../002-agent-workbench/spec.md)) link a PR to a Linear ticket, upload evidence to R2, and record repo-scoped learnings. What they cannot do today:

1. **Atomically claim a Linear ticket.** Two agents started on the same NEURA-XXX silently duplicate work. Linear's assignee field is a soft signal — no CAS, no heartbeat, no auto-release.
2. **Post structured progress that humans see in real time.** Updates today live in agent chat transcripts. Stakeholders rediscover them by opening Linear and finding a PR, or by paging an engineer.
3. **Ask a blocking clarification question.** When an agent hits an ambiguity ("is `frontend/` in scope?", "use shadcn or radix raw?"), it either (a) guesses, (b) hands back to the human via a terminal prompt that no one watches, or (c) stops. There is no canonical "ping a human on Slack, wait until they answer, then continue" primitive.
4. **Carry memory across PRs on the same ticket.** `agent_learning` is keyed `(repo, pr_number, agent_id)`. A four-PR stack on one ticket can't share scoped decisions ("we picked Postgres over Redis for X, here's why") without re-deriving them from PR descriptions.
5. **Span repos.** A single ticket frequently touches `neura` + `frontend` (sometimes more). Evidence + memory queries can't span them without manual joins.
6. **Surface ticket state to humans.** "Which tickets are claimed right now, by what agent, what's the latest update?" requires reading PR comments by hand.

The Linear webhook recovery on 2026-05-26 (PR #181) made it operationally explicit: we have no live view of agent work in flight, only post-hoc PR comments. Stakeholders want a board.

## Goal

Ship a hosted FastMCP server at `POST /mcp/agent-orchestrator` plus a Slack interactivity endpoint and two frontend kanban routes, such that:

- Any Claude Code or Codex agent holding a per-user Neura bearer can: claim a Linear ticket atomically, heartbeat, post structured progress (which fans out to a Linear comment + Slack DM to the assignee), upload evidence (via the existing `pr-evidence` MCP — unchanged), record + search ticket-scoped memory, link multiple repos to one ticket, and call `ask_user_question(...)` that blocks indefinitely until a human submits an answer via a Slack Block Kit modal.
- Humans can open `https://neura.abhirupghosh.com/projects/{id}/board` or `https://neura.abhirupghosh.com/tickets/{linear_issue_id}/board` and see: per-status columns of tickets, claim badge (which agent token, claimed_at, last heartbeat), latest progress summary, open-question count.
- The MCP server's `instructions` field carries an unmissable contract block for `ask_user_question` telling agents to never poll, never loop, and treat the call as a single blocking await.

## Non-goals

- **Replacing Linear as the issue tracker.** Linear remains the system of record for ticket existence, hierarchy, assignees, workflow states. Neura mirrors what it needs and writes back via the existing per-user OAuth path.
- **Replacing GitHub PR-comment review.** Greptile / Devin / human PR review stay in GitHub. This spec doesn't touch PR review fan-out beyond the existing `pr_companion_linear_writeback` flow.
- **A general-purpose human-in-the-loop framework.** `ask_user_question` is intentionally narrow — it routes one structured question to the Linear assignee's Slack DM. Multi-stakeholder approvals, weighted voting, or rich form inputs are out of scope.
- **Agent identity / per-session credentials.** Per the locked decision, one claim per ticket, no per-agent-session ID. The claim_token is the implicit agent identity for the duration of the claim.
- **Renaming or unifying the existing `pr-evidence` / `agent-memory` MCP surfaces.** They stay as separate servers. The new orchestrator server *consumes* them conceptually (a `claim_ticket` response bundles their data) but doesn't re-export their tools.
- **Cross-org tenancy.** Single-tenant for v1; `tenant_scope` columns will be present but not enforced via RLS in the first ship.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Schema | Postgres schema `agent_orchestrator` with tables `ticket_claim`, `ticket_repos`, `ticket_progress`, `ticket_question`, `ticket_learning`. Unique partial index `(linear_issue_id) WHERE released_at IS NULL` enforces single-active claim. | `src/neura/db/migrations/versions/037_agent_orchestrator.py` |
| Repositories | One repo class per table, async, asyncpg, transactional `claim` + `heartbeat` paths. | `src/neura/agent_orchestrator/repos/` |
| MCP server | `POST /mcp/agent-orchestrator` FastMCP Streamable HTTP, bearer-auth (shared `API_AUTH_TOKEN` for reads, per-user tokens for claim/post/ask). | `src/neura/agent_orchestrator/mcp.py` |
| MCP tools | `claim_ticket`, `release_claim`, `heartbeat`, `post_progress`, `ask_user_question`, `wait_for_answer`, `link_ticket_repo`, `unlink_ticket_repo`, `record_ticket_learning`, `search_ticket_learnings`, `list_ticket_learnings`, `get_kanban_board`, `list_active_claims`. | same |
| Linear fan-out | `post_progress` writes a Linear comment on the ticket using the per-user Linear OAuth token stored in `user_linear_tokens_repo`. Same path closes claim when Linear workflow state hits a terminal-done state. | `src/neura/agent_orchestrator/linear_writer.py` |
| Slack fan-out | `post_progress` DMs the Linear assignee using existing Slack client + `SLACK_USER_MAP` / `users.slack_user_id`. | `src/neura/agent_orchestrator/slack_writer.py` |
| Slack interactivity | `POST /webhooks/slack/interactivity` (HMAC-verified via `SLACK_SIGNING_SECRET`) handles Block Kit modal submission → writes `ticket_question.human_answer_md` → wakes the blocked `ask_user_question` waiter. | `src/neura/server/slack_interactivity.py` |
| Long-running MCP | Streamable HTTP chunked keep-alive heartbeats during `ask_user_question` / `wait_for_answer` so neither client nor proxy times out (governed by [ADR-0018](../../decisions/0018-long-running-mcp-tools.md)). | `src/neura/agent_orchestrator/keepalive.py` |
| Reminder cron | Background task pings the assignee every 2h while a question is unanswered; default opt-in, configurable per question via `reminder_interval_seconds`. | `src/neura/agent_orchestrator/reminder.py` |
| Kanban API | `GET /api/boards?scope=project&id=...` and `GET /api/boards?scope=parent_issue&id=...`. Returns columns (workflow states) + tickets with claim + latest-progress + open-question count. | `src/neura/server/api_boards.py` |
| Kanban frontend | `/projects/[id]/board` and `/tickets/[id]/board` Next.js routes; shared `<KanbanBoard scope=… id=…>` component; live updates via existing SSE/SWR pattern. | `frontend/src/app/(dashboard)/projects/[projectId]/board/page.tsx`, `frontend/src/app/(dashboard)/tickets/[ticketId]/board/page.tsx`, `frontend/src/components/kanban/` |
| Docs | New ADRs 0017 + 0018, new architecture doc, new encyclopedia entry, new reference doc, new client-setup integration doc, encyclopedia/db entries. | listed in §Documentation impact below |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | All repos, MCP tool implementations, Linear/Slack writers, and the Streamable HTTP keep-alive loop are `async def`. No thread pool for blocking I/O. |
| Tenant isolation | Tables carry `tenant_id` defaulting to `DEFAULT_TENANT_ID`. RLS not enforced in v1 (per non-goal) but column is present so the policy can land in a follow-on without a schema break. |
| Observability | Every claim/release/post/ask emits a Langfuse span (existing observability layer). Slack DMs and Linear comments are attached as observation events on the span. Failed fan-outs surface in `/healthz` via a counter. |
| Reversibility | All writes are append-only or soft-release (`released_at`, `answered_at`). Hard deletes only via explicit MCP tools with audit rows in the `revisions` pattern from `agent_workbench`. |
| Tools, not codebases | Every new capability ships as an MCP tool. No Python module that other repos pip-install. |
| Auth | Per [ADR-0004](../../decisions/0004-better-auth-and-per-user-tokens.md): API_AUTH_TOKEN gates reads; per-user tokens (minted at `/settings/api-keys`) gate claim/post/ask. Slack interactivity verifies `SLACK_SIGNING_SECRET`. |
| Transport | Streamable HTTP via FastMCP, mounted inside FastAPI per [ADR-0003](../../decisions/0003-mcp-transport-streamable-http.md) and [ADR-0009](../../decisions/0009-fastmcp-mounted-inside-fastapi.md). New ADR-0018 extends the pattern with chunked keep-alives for indefinite-blocking calls. |

## Tests / verification

| Gate | How |
|---|---|
| Unit (repos) | `uv run pytest tests/agent_orchestrator/test_repos.py` — claim atomicity (concurrent claim attempts; only one wins), heartbeat extends expiry, release clears active row, ticket_repos uniqueness. |
| Unit (MCP tools) | `uv run pytest tests/agent_orchestrator/test_mcp_tools.py` — tool I/O contracts, error mapping, `instructions` field text presence. |
| Unit (long-running) | `uv run pytest tests/agent_orchestrator/test_keepalive.py` — chunked heartbeat emission cadence, cancel on client disconnect, answer arrival wakes the waiter. |
| Integration (Linear/Slack fan-out) | `uv run pytest tests/agent_orchestrator/test_fanout.py` — `respx`-mocked Linear GraphQL + Slack chat.postMessage; verifies one comment + one DM per `post_progress`; assignee resolution chooses the right Slack user; missing-token paths degrade gracefully (in-DB only, no exception bubbles to MCP caller). |
| Integration (Slack interactivity) | `uv run pytest tests/agent_orchestrator/test_slack_interactivity.py` — Block Kit modal submission with valid signature writes the answer + wakes a blocked `wait_for_answer`. Invalid signature → 401. |
| E2E (kanban) | Playwright spec under `frontend/e2e/desktop/kanban.spec.ts` — sign in, open `/projects/<id>/board`, see two columns + one claimed ticket badge after seeding via MCP. |
| E2E (agent flow) | `tests/agent_orchestrator/test_e2e_agent_flow.py` — full loop: API key holder calls `claim_ticket` → `post_progress` (verify Linear comment + Slack DM via `respx`) → `ask_user_question` (verify Slack modal posted; webhook callback unblocks waiter) → `release_claim`. |
| Lint | `uv run ruff check src tests` + `uv run ruff format --check src tests`. |
| Docs gate | `uv run neura docs check --format json` passes; new pairs valid; `uv run neura docs index check --format json` clean. |
| Migration | `uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head` runs cleanly on a fresh Postgres + on the staging DB. Down-revision tested in CI. |

## Phasing

Five PRs, stacked. Each PR has its own tests and ships independently behind a feature flag (`AGENT_ORCHESTRATOR_ENABLED`, default false outside dev until phase 5 lands).

| # | Branch | Scope | Subagents |
|---|---|---|---|
| 1 | `feat/orch-a-schema-and-claim` | Alembic migration 037; repos; tests; no MCP wiring. | database + backend-testing |
| 2 | `feat/orch-b-mcp-claim-and-post` | New MCP server + tools for claim/heartbeat/release/post_progress/list_active_claims. No Linear/Slack fan-out yet; writes DB only. | backend + backend-testing |
| 3 | `feat/orch-c-linear-slack-fanout` | Fan-out on `post_progress`; Linear comment writer; Slack DM writer; assignee resolution; integration tests with `respx`. | backend + e2e-testing |
| 4 | `feat/orch-d-ask-user-question` | `ask_user_question` + `wait_for_answer` MCP tools; Streamable HTTP keep-alive; Slack interactivity endpoint; Block Kit modal; reminder cron; ADR-0017 + ADR-0018 land here. | backend + e2e-testing |
| 5 | `feat/orch-e-kanban` | `/api/boards` route; `/projects/[id]/board` + `/tickets/[id]/board` pages; shared component; SSE wiring; Playwright spec; docs (architecture + encyclopedia + reference + integration); feature flag flipped on for staff. | frontend + frontend-testing + e2e-testing |

Within each PR, the workflow follows the standard Neura loop (lint + tests + Greptile ≥ 4/5 + Linear update). PRs 1-4 base on `main`; PR 5 bases on PR 4's branch (stacked).

## Documentation impact

These are not optional. Each lands inside the PR that introduces the surface.

| Doc | Where | When |
|---|---|---|
| ADR-0017 — Ticket claim ownership lives in Neura DB | `docs/decisions/0017-ticket-claim-ownership.md` | PR 1 |
| ADR-0018 — Long-running MCP tool pattern (Streamable HTTP keep-alives) | `docs/decisions/0018-long-running-mcp-tools.md` | PR 4 |
| Architecture doc — Agent Orchestration | `docs/architecture/agent-orchestration.md` | PR 5 |
| Encyclopedia entry — Agent Orchestration | `docs/encyclopedia/agent-orchestration.md` | PR 5 |
| Encyclopedia DB entries | `docs/encyclopedia/db/ticket_claim.md` + four more | PR 1 |
| Reference doc — `/mcp/agent-orchestrator` | `docs/reference/mcp/agent-orchestrator.md` | PR 2 (initial) → updated each PR |
| Integration snippet — MCP client setup | `docs/integrations/agent-orchestrator-mcp-claude-md-snippet.md` | PR 5 |
| Architecture index update | Add row to `docs/architecture/CLAUDE.md` Modules table | PR 5 |
| Reference index update | Add row to `docs/reference/CLAUDE.md` + `docs/reference/mcp/CLAUDE.md` | PR 2 |
| Decisions index update | Add rows to `docs/decisions/CLAUDE.md` | PRs 1 and 4 |
| Root `CLAUDE.md` MCP section | Update the "Neura also hosts an MCP server" paragraph to mention `/mcp/agent-orchestrator` | PR 5 |

## Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| `ask_user_question` calls left open indefinitely if assignee is offline forever | Med | Med | Reminder cron pings every 2h; agent may call `release_claim` to abandon; admin-only `cancel_question` MCP tool clears stuck rows. Default policy decided as Open Question #1 below. |
| Streamable HTTP intermediaries (Cloudflare, Railway edge) closing long-idle connections | High | High | Emit a chunked event every 30s. Validate against Railway HTTP timeouts in PR 4's E2E. If still cut, switch to short-poll pattern (`ask_user_question` returns a `question_id`, agent re-invokes `wait_for_answer` repeatedly). |
| Linear OAuth token expiry mid-claim | Med | Med | Re-use existing refresh path in `linear_token_manager`. On refresh failure, fall back to write-only-to-DB; `/api/boards` surfaces a `mirror_status="pending_token_refresh"` flag. |
| Slack DM rate limits when many agents post progress | Low | Med | Coalesce: ≤ 1 DM per ticket per 60s; subsequent updates collapse into a thread reply. Implement in `slack_writer.py`. |
| Concurrent `claim_ticket` race | Med | High | Postgres unique partial index is the atomic guarantee. Repo uses a single `INSERT ... ON CONFLICT DO NOTHING RETURNING claim_token` statement. Test under `pytest-asyncio` with N=20 contenders. |
| `ticket_progress` table growth | Low | Low | Append-only, but per-ticket cap is small (~ dozens of updates). Partial index on `(linear_issue_id, posted_at DESC)`. Reassess at 1M rows. |
| Feature creep into a "general HITL framework" | Med | Med | Non-goals are explicit. PRs reject scope additions; new HITL features land as separate specs. |

## Exit criteria

- [x] Postgres schema `agent_orchestrator` + 5 tables + indexes live on production via Alembic head (NEU-2, migration 037).
- [x] `POST /mcp/agent-orchestrator` reachable on `https://api.neura.abhirupghosh.com`; setup page at `/mcp/agent-orchestrator/setup` (NEU-3).
- [x] All MCP tools registered and callable; `instructions` field includes the `ask_user_question` contract block verbatim (NEU-3, NEU-5).
- [x] Concurrent `claim_ticket` test passes under N≥20 contenders, single winner each run, no exceptions (NEU-2 repo tests).
- [x] A test claim posted from a sandbox agent emits exactly one Linear comment + one Slack DM to the assignee within 5s of `post_progress` (NEU-4).
- [x] `ask_user_question` from a Claude Code session blocks ≥ 30 minutes without disconnect; modal submission from Slack wakes the waiter and the answer text returns to the agent (NEU-5).
- [x] `/projects/<id>/board` and `/tickets/<id>/board` render claim + progress + question state for at least one ticket per workflow state (NEU-6).
- [x] ADR-0017 and ADR-0018 accepted; project status flips to `shipped` (NEU-5 + NEU-6).
- [ ] Dogfood pass: this very spec's first epic ticket is created by an agent calling the new `claim_ticket` → `post_progress` → `release_claim` loop end-to-end. (Validated post-merge.)
- [ ] **Go-live env flip:** set `ORCHESTRATOR_REAPER_ENABLED=true` and `ORCHESTRATOR_REMINDER_ENABLED=true` in Infisical (`prod` env). Documented in `.env.example`; flipped at deploy time, not in PR code.

## Implementation log

| Phase | Branch | Linear | Summary |
|---|---|---|---|
| 1 | `feat/orch-a-schema-and-claim` | NEU-2 | Alembic migration 037 + `agent_orchestrator` schema + Pydantic models + 5 async repos. Atomic claim via unique partial index. ADR-0017 accepted. |
| 2 | `feat/orch-b-mcp-claim-and-post` | NEU-3 | Hosted FastMCP server at `POST /mcp/agent-orchestrator`. Nine DB-only tools (claim/heartbeat/release/post_progress/learnings/repos/get_kanban_board/list_active_claims). |
| 3 | `feat/orch-c-linear-slack-fanout` | NEU-4 | Linear comment writer + Slack DM writer + assignee resolution + mirror-state columns (migration 038). |
| 4 | `feat/orch-d-ask-user-question` | NEU-5 | `ask_user_question` + `wait_for_answer` MCP tools, Streamable HTTP keep-alives, Slack interactivity endpoint, Block Kit modal, reminder cron, reaper. ADR-0018 accepted. |
| 5 | `feat/orch-e-kanban-and-docs` | NEU-6 | Kanban API (`/api/projects/[id]/board`, `/api/tickets/[id]/board`, `/api/tickets/[id]/timeline`), Next.js board pages with five-column Agent Activity toggle, per-ticket detail drawer, architecture doc, spec status flipped to `shipped`. |

## Open questions

1. **`ask_user_question` offline-assignee policy.** Default: keep blocking + Slack reminder ping every 2h. Alternatives: escalate to a channel after N minutes; fall back to a Linear comment + email mention. PR 4 must implement the chosen default; the others remain configurable per question via the MCP tool args.
2. **Where does the kanban surface live in the existing nav?** `/projects/[id]/board` is uncontested; the parent-issue mode (`/tickets/[id]/board`) is new IA. Resolve during PR 5 design review.
3. **Cross-org ticket claims.** Out of scope for v1 but the `tenant_id` column shape should be locked in PR 1 to avoid a future schema break. Confirm before PR 1 ships.
4. **Reminder cron host.** Background task inside the API process is the simplest; the worker service (`neura-worker`) is cleaner long-term. PR 4 chooses; trade-off documented in that PR's commit message.

## References

- Builds on: [Project 002 — Agent Workbench](../002-agent-workbench/spec.md)
- Related: [`docs/architecture/tasks-linear-sync-stacked-prs.md`](../../architecture/tasks-linear-sync-stacked-prs.md)
- Transport: [ADR-0003](../../decisions/0003-mcp-transport-streamable-http.md), [ADR-0009](../../decisions/0009-fastmcp-mounted-inside-fastapi.md)
- Auth: [ADR-0004](../../decisions/0004-better-auth-and-per-user-tokens.md)
- New ADRs landing in this project: [0017](../../decisions/0017-ticket-claim-ownership.md), [0018](../../decisions/0018-long-running-mcp-tools.md)
- Linear: [NEU-1 — MCP Ticket Orchestration (epic)](https://linear.app/platform/issue/NEU-1)
  - [NEU-2 — Phase 1: Schema + repos](https://linear.app/platform/issue/NEU-2)
  - [NEU-3 — Phase 2: FastMCP server (DB-only)](https://linear.app/platform/issue/NEU-3)
  - [NEU-4 — Phase 3: Linear + Slack fan-out](https://linear.app/platform/issue/NEU-4)
  - [NEU-5 — Phase 4: `ask_user_question` + Slack interactivity + ADRs accepted](https://linear.app/platform/issue/NEU-5)
  - [NEU-6 — Phase 5: Kanban + docs + feature flag flip](https://linear.app/platform/issue/NEU-6)
