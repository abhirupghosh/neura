---
doc_id: architecture.agent-orchestration
title: "Agent Orchestration — Architecture"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-26'
last_updated: '2026-05-26'
last_reviewed_at: '2026-05-26'
review_due_at: '2026-08-26'
review_cadence: 90d
human_summary: "End-to-end map of the agent-orchestration substrate — Postgres schema, hosted FastMCP server, Linear + Slack fan-out, ask_user_question modal, reaper cron, kanban API + Next.js board pages."
machine_summary: "Project 013 ships the agent_orchestrator Postgres schema (5 tables) + POST /mcp/agent-orchestrator FastMCP server (11 tools) + Linear comment / Slack DM fan-out on post_progress + Slack interactivity webhook for ask_user_question + reaper task releasing stale claims + reminder cron + read API at /api/projects/{id}/board and /api/tickets/{id}/board + Next.js kanban with five-column Agent Activity toggle."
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
- database
related_docs:
  implements:
  - projects.013-mcp-ticket-orchestration
  depends_on:
  - architecture.overview
  - architecture.mcp-transport
  governed_by:
  - decisions.0017-ticket-claim-ownership
  - decisions.0018-long-running-mcp-tools
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0004-better-auth-and-per-user-tokens
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.agent-orchestration
  - architecture.tasks-linear-sync-stacked-prs
recommended_next_docs:
- encyclopedia.agent-orchestration
- projects.013-mcp-ticket-orchestration
- architecture.mcp-transport
disclosure_group: reference
source_paths:
  md: docs/architecture/agent-orchestration.md
  html: docs/architecture/agent-orchestration.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-26'
  author: backend-agent
  change_type: created
  summary: Authored alongside NEU-6 (Phase 5 of project 013) — kanban API, frontend, and final architecture doc.
  content_changed: true
  reviewers: []
  related_pr: null
order: 16
summary: "End-to-end architecture of agent orchestration — schema, MCP, Linear/Slack fan-out, kanban."
---

# Agent Orchestration — Architecture

> **Companion HTML:** [agent-orchestration.html](agent-orchestration.html)

Project [013 — MCP Ticket Orchestration](../projects/013-mcp-ticket-orchestration/spec.md) turns Linear tickets into the coordination substrate for scattered Claude Code + Codex agents. This document is the system map: every component, where it lives in the codebase, and how the pieces talk to each other.

The governing decisions are [ADR-0017](../decisions/0017-ticket-claim-ownership.md) (claim state lives in Neura DB, not Linear) and [ADR-0018](../decisions/0018-long-running-mcp-tools.md) (long-running MCP tools via Streamable HTTP keep-alive). For domain terms, see the [encyclopedia entry](../encyclopedia/agent-orchestration.md).

## Components

| Component | Path | Role |
|---|---|---|
| Postgres schema | Alembic `037_agent_orchestrator` | Five tables: `ticket_claim`, `ticket_repos`, `ticket_progress`, `ticket_question`, `ticket_learning`. The unique partial index `uq_ticket_claim_active` is the atomic guarantee. |
| Repositories | `src/neura/agent_orchestrator/repositories.py` | Async asyncpg CRUD per table. Batch helpers (`list_active_for_issues`, `latest_for_issues`, `count_open_for_issues`, `list_for_issues`, `count_recent_for_issues`) power the kanban overlay in one round-trip per repo. |
| FastMCP server | `src/neura/agent_orchestrator/orchestrator_mcp.py` | Streamable-HTTP MCP at `POST /mcp/agent-orchestrator`. 11 tools: `claim_ticket`, `heartbeat`, `release_claim`, `post_progress`, `ask_user_question`, `record_ticket_learning`, `search_ticket_learnings`, `link_ticket_repo`, `list_ticket_repos`, `get_kanban_board`, `list_active_claims`. |
| Linear writer | `src/neura/agent_orchestrator/linear_writer.py` | Fans `post_progress` out to a Linear issue comment via per-user OAuth tokens. Mirror state lands in the `mirrored_to_linear` / `linear_comment_id` columns. |
| Slack notifier | `src/neura/agent_orchestrator/slack_notifier.py` | Fans `post_progress` out to a Slack DM on the assignee. Coalesces multiple updates per minute into one thread. Mirror state lands in `mirrored_to_slack` / `slack_thread_ts` / `slack_channel`. |
| Question waiter | `src/neura/agent_orchestrator/question_waiter.py` + `keepalive.py` | The `ask_user_question` tool blocks indefinitely on a per-question `asyncio.Event` set by the Slack interactivity webhook. Streamable HTTP keep-alives keep the upstream connection warm (ADR-0018). |
| Slack interactivity | `src/neura/server/slack_interactivity.py` | Receives the modal-submission payload, calls `TicketQuestionRepository.answer(...)`, and wakes the waiter. |
| Reaper | `src/neura/agent_orchestrator/reaper.py` | Background task that releases every claim whose `last_heartbeat_at` is past `claim_ttl_seconds`. Released rows get `released_reason='heartbeat_timeout'`. |
| Reminder cron | `src/neura/agent_orchestrator/reminder_cron.py` | Pings the assignee every two hours per open question. |
| Workflow hook | `src/neura/agent_orchestrator/workflow_hook.py` | Linear webhook handler that releases the claim when an issue transitions to a terminal workflow state (`released_reason='workflow_terminal'`). |
| Kanban API | `src/neura/server/api_agent_orchestrator.py` | HTTP read surface: `GET /api/projects/{id}/board`, `GET /api/tickets/{id}/board`, `GET /api/tickets/{id}/timeline`. |
| Kanban frontend | `frontend/src/components/linear/kanban-board.tsx` + `ticket-kanban-board.tsx` + `agent-orchestrator-detail-drawer.tsx` | Project + ticket kanban with a five-column "Agent Activity" toggle persisted in `localStorage`, plus a right-side timeline drawer. |

## Request flow — `post_progress`

```
Agent (Claude Code / Codex)
  │  MCP tool: post_progress(claim_token, summary, …)
  ▼
POST /mcp/agent-orchestrator                              ← FastMCP, bearer-auth
  │  TicketProgressRepository.append(...)                 ← Postgres write
  │  TicketClaimRepository.heartbeat(...)                 ← refresh TTL
  │
  ├── Linear writer ─► PATCH /api/linear/issues/{id}/comments  (per-user OAuth)
  │                                                          ↳ mirrored_to_linear=true
  │                                                          ↳ linear_comment_id=lc-XX
  │
  └── Slack notifier ─► chat.postMessage                     (assignee DM, threaded)
                                                              ↳ mirrored_to_slack=true
                                                              ↳ slack_thread_ts=12.34
```

Fan-out runs inline in the tool handler. Failures are non-fatal — the DB write is the system-of-record; mirror flags surface the partial-success path in the kanban drawer.

## Request flow — `ask_user_question`

```
Agent
  │  MCP tool: ask_user_question(claim_token, prompt, options=…)
  ▼
POST /mcp/agent-orchestrator                              ← FastMCP keeps the
  │  TicketQuestionRepository.create(...)                    Streamable HTTP
  │  Slack: open Block Kit modal in assignee DM              connection open
  │  await question_waiter.wait_for(question_id)             via 30s heartbeat
  │      │                                                   chunks (ADR-0018).
  │      │  ← (assignee submits Slack modal)
  │      ▼
  │  POST /webhooks/slack/interactivity
  │     │  TicketQuestionRepository.answer(question_id, answer)
  │     │  question_waiter.notify(question_id, answer)
  │     ▼
  │  ← waiter wakes, returns the answer
  ▼
Agent receives the answer text and resumes.
```

If the assignee never answers, the reminder cron pings them every 2h. Operators can call admin `cancel_question` to release stuck rows.

## Request flow — kanban board

```
Browser
  │  GET /api/proxy/projects/{id}/board    (Next.js proxy adds X-User-Id + Bearer)
  ▼
GET /api/projects/{id}/board               (FastAPI, api_agent_orchestrator)
  │  require_project_role_for_request(..., viewer)
  │  project_repo.get(project_id)
  │  linear_issue_repo.list_by_project(linear_project_id)
  │  agent_orchestrator pool:
  │    ├── ticket_claim.list_active_for_issues(ids)        ← 1 query
  │    ├── ticket_progress.latest_for_issues(ids)          ← 1 query (DISTINCT ON)
  │    ├── ticket_question.count_open_for_issues(ids)      ← 1 query
  │    ├── ticket_repos.list_for_issues(ids)               ← 1 query
  │    └── ticket_learning.count_recent_for_issues(ids)    ← 1 query
  │
  └── return { project_id, issues: [{ issue, overlay }] }
                                                            ↳ 5 round-trips, batched.
```

SWR polls every 15s. The five-column toggle (Linear states ↔ Agent activity) is pure client logic — `classifyAgentColumn` + `binAgentColumns` in `frontend/src/lib/api/agent-orchestrator.ts`. The toggle preference persists in `localStorage` under `neura.kanban.column_mode`.

## Schema

```
agent_orchestrator
  ├── ticket_claim         (uq_ticket_claim_active partial index = atomic claim)
  ├── ticket_repos         (link table; (linear_issue_id, repo_full_name) unique)
  ├── ticket_progress      (append-only; mirror-state columns added by 038)
  ├── ticket_question      (open question ↔ Slack modal ↔ answer)
  └── ticket_learning      (tsvector full-text index for search_ticket_learnings)
```

Full DDL lives in Alembic migrations `037_agent_orchestrator.py` and `038_agent_orchestrator_progress_mirror.py`. The reference page is at [reference/db/agent_orchestrator.md](../reference/db/agent_orchestrator.md).

## Environment variables

| Variable | Where | Purpose |
|---|---|---|
| `AGENT_WORKBENCH_DATABASE_URL` | API process | DSN for the `agent_orchestrator` schema (shared Postgres). Falls back to `DESIGN_SYSTEM_DATABASE_URL`. |
| `AGENT_ORCHESTRATOR_ENABLED` | API process | Feature flag — false outside dev until Phase 5 (NEU-6) ships. |
| `ORCHESTRATOR_REAPER_ENABLED` | API process | Enables the stale-claim reaper background task. Default `false`; flipped to `true` at NEU-6 go-live. |
| `ORCHESTRATOR_REMINDER_ENABLED` | API process | Enables the open-question reminder cron. Default `false`; flipped to `true` at NEU-6 go-live. |
| `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` | API process | Required for the Slack DM fan-out + interactivity webhook. |
| `LINEAR_API_KEY` (per-user OAuth) | Per-user | Used by the Linear writer; resolved via `TokenManager.get_valid_token(user_id)`. |

All secrets live in Infisical; agents resolve them via `infisical run --` (see root `CLAUDE.md`).

## Deployment notes

- The reaper + reminder cron run as background tasks inside the API process (`main.py`'s `_start_orchestrator_background_tasks`). For higher fan-out we can promote them to the `neura-worker` service.
- The agent-orchestrator MCP server is mounted at `POST /mcp/agent-orchestrator` (Streamable HTTP, bearer-auth). The shared `API_AUTH_TOKEN` covers reads; writes (claim, post_progress, ask_user_question, learnings) require a per-user token issued through `/api/me/api-token`.
- The kanban frontend hits the backend through the Next.js server-side proxy at `/api/proxy/...` so no auth secrets reach the browser.
- Public setup URL for new agent integrations: `https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/setup`.

## Failure modes

| Failure | Behaviour | Mitigation |
|---|---|---|
| `post_progress` Linear writer fails | DB row persists with `mirrored_to_linear=false`. | Drawer shows ⚠️; backfill via `update_mirror_state`. |
| `post_progress` Slack writer fails | Same — `mirrored_to_slack=false`. | Same. |
| Streamable HTTP connection cut mid `ask_user_question` | Caller sees `client_disconnect`; row stays open. | Reminder cron + admin `cancel_question`. |
| Reaper sees stale claim | Releases with `released_reason='heartbeat_timeout'`. | Next `claim_ticket` succeeds atomically. |
| Workflow terminal hook fires mid-claim | Workflow hook releases with `released_reason='workflow_terminal'`. | Agent's next call gets `ClaimReleasedError` and stops. |

## See also

- [Project 013 spec](../projects/013-mcp-ticket-orchestration/spec.md) — scope, phasing, exit criteria.
- [Encyclopedia: Agent Orchestration](../encyclopedia/agent-orchestration.md) — domain terms.
- [ADR-0017](../decisions/0017-ticket-claim-ownership.md) — why claim state lives in Neura.
- [ADR-0018](../decisions/0018-long-running-mcp-tools.md) — long-running MCP tool pattern.
- [MCP client setup](../../src/neura/agent_orchestrator/docs/MCP_CLIENT_SETUP.md) — drop-in `claude mcp add` snippet.
