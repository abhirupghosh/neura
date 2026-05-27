---
doc_id: encyclopedia.agent-orchestration
title: "Agent Orchestration — Glossary"
section: encyclopedia
type: concept
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-26'
last_updated: '2026-05-26'
last_reviewed_at: '2026-05-26'
review_due_at: '2026-08-26'
review_cadence: 90d
human_summary: Glossary for agent orchestration — ticket claim, claim_token, heartbeat, reaper, ticket progress, ask_user_question, ticket-scoped learning, the agent_orchestrator Postgres schema.
machine_summary: Defines TicketClaim (atomic single-active enforced by uq_ticket_claim_active partial index), claim_token, heartbeat + reaper, TicketRepoLink, TicketProgress, TicketQuestion (blocking ask_user_question), TicketLearning (tsvector-ranked), and the agent_orchestrator schema introduced by migration 037 for project 013.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agent-orchestration
- mcp
- database
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0017-ticket-claim-ownership
  - decisions.0018-long-running-mcp-tools
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.013-mcp-ticket-orchestration
  - reference.db.agent-orchestrator
  - encyclopedia.mcp
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/agent-orchestration.md
  html: docs/encyclopedia/agent-orchestration.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-26'
  author: database-agent
  change_type: created
  summary: Authored alongside NEU-2 (Phase 1 of project 013) — schema + repos. ADRs 0017/0018 already accepted in the same PR series.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Agent Orchestration — Glossary

> **Companion HTML:** [agent-orchestration.html](agent-orchestration.html)

Domain terms for the agent-orchestration substrate introduced by [project 013](../projects/013-mcp-ticket-orchestration/spec.md). The reference schema lives at [reference/db/agent_orchestrator.md](../reference/db/agent_orchestrator.md); the governing decisions are [ADR-0017](../decisions/0017-ticket-claim-ownership.md) (claim state lives in Neura DB) and [ADR-0018](../decisions/0018-long-running-mcp-tools.md) (long-running MCP tool pattern).

## `agent_orchestrator` schema

The Postgres schema holding every table in this subsystem. Created by Alembic migration `037_agent_orchestrator`. Five tables, no FK constraints crossing schemas, no RLS in v1 (`tenant_id` columns are present but unenforced — see project 013 non-goals).

## Ticket claim

A row in `agent_orchestrator.ticket_claim` representing "one agent holds this Linear ticket." At most one row per `linear_issue_id` has `released_at IS NULL`, enforced by the unique partial index `uq_ticket_claim_active`. Lifecycle:

1. `claim_ticket` — `INSERT ... ON CONFLICT DO NOTHING RETURNING claim_token`. Conflict means the ticket is already claimed; the repo raises `ClaimConflictError` carrying the active claim's metadata.
2. `heartbeat(claim_token)` — single-row `UPDATE` extending `last_heartbeat_at = now()`. Raises `ClaimReleasedError` if the row is already released.
3. `release(claim_token, reason)` — soft-release; sets `released_at` and `released_reason`. Idempotent.
4. Reaper — background task that releases any row where `last_heartbeat_at < now() - claim_ttl_seconds * interval '1 second'`, setting `released_reason = 'heartbeat_timeout'`.

## `claim_token`

The UUID minted by the database on insert; the **only** identifier agents present back to the orchestrator for subsequent calls (heartbeat, post_progress, ask_user_question, release). Per the locked architecture decision in project 013, this token *is* the implicit agent identity for the duration of the claim — there is no separate per-agent-session ID.

## `released_reason`

Enum (Postgres `CHECK` constraint) on `ticket_claim.released_reason`: one of `manual_release`, `heartbeat_timeout`, `workflow_terminal`, `client_disconnect`. Captured for kanban diagnostics and post-mortem analysis.

## Reaper

Periodic background coroutine (host TBD — PR 4 chooses between API process vs `neura-worker`) that runs `TicketClaimRepository.reap_stale()` every 60s. Releases any claim whose heartbeat is past `claim_ttl_seconds`. The query is a single indexed `UPDATE`; the reaper is the only path through which `released_reason = 'heartbeat_timeout'` rows are created.

## Ticket-repo link

Row in `agent_orchestrator.ticket_repos` mapping one Linear ticket to one repository (`(linear_issue_id, repo_full_name)` is unique). A single ticket frequently touches multiple repos (`neura` + `frontend`); this table is how the orchestrator and the kanban view know which repos to scope evidence and progress to.

## Ticket progress

Append-only row in `agent_orchestrator.ticket_progress` representing one structured update from an agent (`summary`, optional `details`, optional `evidence_refs` JSON array of pointer dicts like `{"kind": "pr_evidence", "id": "..."}`). PR 3 fans each insert out to a Linear comment and a Slack DM to the assignee. `claim_token` is nullable so progress can be posted on a released ticket (e.g. a final "released" note).

## Ticket question (`ask_user_question`)

Row in `agent_orchestrator.ticket_question` representing one blocking clarification request. Created by the `ask_user_question` MCP tool (PR 4). Carries `prompt`, optional Block Kit `options`, and a `question_id` UUID. Lifecycle:

1. Created with `answered_at = NULL` and `released_at = NULL`.
2. `set_slack_message_ts` when the Block Kit modal is posted to the assignee.
3. `answer(question_id, answer, answered_by_user_id)` from the Slack interactivity webhook — raises `QuestionAlreadyAnsweredError` if the row is already answered (defense against duplicate webhook delivery).
4. `release(question_id, reason)` for explicit cancellation.

The corresponding MCP tool blocks indefinitely via Streamable HTTP chunked keep-alives — see [ADR-0018](../decisions/0018-long-running-mcp-tools.md).

## Ticket learning

Row in `agent_orchestrator.ticket_learning` representing one piece of ticket-scoped agent memory. Mirrors the `agent_workbench.agent_learning` shape but scoped by `linear_issue_id` rather than `(repo, pr_number)` so a multi-PR stack on one ticket shares decisions. Fields: `kind` ∈ {`root_cause`, `pattern`, `surprise`, `gotcha`, `decision`, `reference`}; `severity` ∈ {`info`, `warn`, `blocker`}; `tags TEXT[]`; full-text `tsv` tsvector (title weight A, body weight B) backing `ts_rank_cd` ranked search.

## Unique partial index `uq_ticket_claim_active`

The single atomic guarantee in this subsystem. Defined as `CREATE UNIQUE INDEX uq_ticket_claim_active ON agent_orchestrator.ticket_claim (linear_issue_id) WHERE released_at IS NULL`. The repo's `claim` method relies on it via `ON CONFLICT (linear_issue_id) WHERE released_at IS NULL DO NOTHING`. Production runbooks should create this index `CONCURRENTLY` when applying to a hot DB (the migration body uses the non-concurrent form so it runs inside Alembic's transaction).

## Loose user-id coupling

Every `*_user_id` column is `UUID` keyed to `users.id` but **without a FK constraint** — the same pattern `agent_workbench` uses. Reason: agents may post progress for a user record that has not yet replicated into the local users table; a hard FK would block writes. Mismatches are surfaced by the orchestrator's logging, not by Postgres.

## `/mcp/agent-orchestrator` MCP server

The hosted FastMCP server that exposes the schema above to remote agents. Mounted on the main Neura FastAPI app at `/mcp/agent-orchestrator` over Streamable HTTP; bearer-auth gated by the shared `mcp_auth` middleware. NEU-3 (Phase 2) shipped 9 tools — `claim_ticket`, `release_ticket`, `heartbeat`, `post_progress`, `record_ticket_learning`, `link_repo` (writes) and `get_ticket_context`, `search_ticket_learnings`, `list_repos` (reads). NEU-5 (Phase 4) added two long-running tools, taking the total to **11**: `ask_user_question(linear_issue_id, prompt, claim_token?, options?, slack_user_email?)` blocks indefinitely while emitting an MCP progress notification every `MCP_KEEPALIVE_INTERVAL_SECONDS` (default 30s) so Cloudflare / Railway never close the idle HTTP chunked response; the Slack interactivity webhook (`POST /webhooks/slack/interactivity`, ADR-0018 §Decision 2) verifies the signing-secret HMAC and resolves the row's `answer` + `answered_at` columns plus the in-process `asyncio.Event` waiter. `wait_for_answer(question_id, max_wait_seconds=1800)` is the bounded-wait companion used by the `MCP_LONG_POLL_DISABLED=true` short-poll fallback — idempotent on already-answered rows, returns `{"status": "timeout"}` on expiry. Client disconnect mid-wait marks the row `released_reason='client_disconnect'` and raises `CancelledError`. Writes require a per-user bearer; reads accept the shared `API_AUTH_TOKEN`. Two operator-gated background loops complete the surface: `ORCHESTRATOR_REAPER_ENABLED=true` runs `reaper.run_reaper` every 60s (sweeps `last_heartbeat_at < now() - claim_ttl_seconds` claims, marks `released_reason='heartbeat_timeout'`); `ORCHESTRATOR_REMINDER_ENABLED=true` runs a 2-hour cron that DMs reminders for unanswered `ticket_question` rows newer than 7 days. The server's `instructions` field carries the lifecycle preamble plus the verbatim ADR-0018 §Decision 4 contract paragraph for `ask_user_question`.

Client-setup guide: [`src/neura/agent_orchestrator/docs/MCP_CLIENT_SETUP.md`](../../src/neura/agent_orchestrator/docs/MCP_CLIENT_SETUP.md). Public setup URL (no bearer required): https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/setup.

## Kanban surface

NEU-6 (Phase 5) adds the read-side HTTP API and the Next.js kanban that surfaces every orchestrator overlay to humans. Three endpoints — `GET /api/projects/{id}/board`, `GET /api/tickets/{linear_issue_id}/board`, `GET /api/tickets/{linear_issue_id}/timeline` — sit behind the shared rate-limit + api-auth dependencies and compute the overlay in a single round-trip per orchestrator repo via the new `list_*_for_issues` batch helpers. The frontend (`frontend/src/components/linear/kanban-board.tsx`, `ticket-kanban-board.tsx`, `agent-orchestrator-detail-drawer.tsx`) renders both the legacy Linear-states columns and a new **five-column Agent Activity view** (Open / Claimed / In Progress / Awaiting Human / Done). The classifier (`classifyAgentColumn` in `frontend/src/lib/api/agent-orchestrator.ts`) is pure and unit-tested. The toggle preference persists in `localStorage` under `neura.kanban.column_mode`. The right-side detail drawer streams the per-ticket timeline (latest 50 progress entries with mirror-state icons, every open question with a Slack link, recent learnings). SWR polls every 15s.

### Surfaces

| Path | What it shows | Card click |
|---|---|---|
| `/projects/{projectId}/board` | Linear issues for a Neura project (project-scoped). | Opens the timeline drawer. |
| `/tickets/{linearIssueId}/board` | Parent ticket + every sub-issue (epic-scoped). | Opens the timeline drawer. |
| `/board` | Central entry; auto-redirects to `/teams/{teamId}/board` for the last-selected or first cached team. | n/a (redirect-only) |
| `/teams/{teamId}/board` | Root issues for a Linear team (`parent_id IS NULL`). Parents render a "N sub-issues →" chip + primary-ring. | Chip card drills into `/tickets/{identifier}/board`; leaf card opens the drawer. |

The team-board surface adds two endpoints under the same auth gate: `GET /api/teams/board` (teams with at least one cached issue) and `GET /api/teams/{team_id}/board` (root issues + overlay + `child_count`). Sub-issues are deliberately hidden at the team level — the parent's chip + drill-down maintains the "one screen per scope" mental model rather than collapsing every level into a flat list. The six-tile `BoardInsightsBanner` is shared across the ticket-board and team-board so the user reads the same vocabulary (tickets / active claims / in progress / open questions / recent learnings / linked repos) regardless of scope.

## Related

- [Project 013 spec](../projects/013-mcp-ticket-orchestration/spec.md)
- [Architecture: Agent Orchestration](../architecture/agent-orchestration.md)
- [ADR-0017 — Ticket claim ownership](../decisions/0017-ticket-claim-ownership.md)
- [ADR-0018 — Long-running MCP tools](../decisions/0018-long-running-mcp-tools.md)
- [Schema reference](../reference/db/agent_orchestrator.md)
- [MCP — Glossary](mcp.md)
