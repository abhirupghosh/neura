---
doc_id: projects.036-agent-mesh
title: '036 — Agent Mesh: live agent directory and messaging'
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-11-28'
last_updated: '2026-11-28'
last_reviewed_at: '2026-11-28'
review_due_at: '2027-02-26'
review_cadence: 90d
human_summary: 'One place to see every running coding-agent session by host and owner, and to message any of them, so agents and people stop relaying messages by hand.'
machine_summary: 'Agent Mesh: per-host live session registry fed by the code-telemetry daemon, a message service in Neura with deterministic routing (wake, hook, slack), a hook inbox shipped through agent-skills for Claude, Codex, Grok and Gemini, wake adapters for T3 Code, Claude background sessions, Codex app-server and Devin, an /agents dashboard page, neura mesh CLI and three workbench MCP tools. 21 build slices in 6 waves across neura, code-telemetry and agent-skills.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agent-mesh
- code-telemetry-daemon
- agent-workbench
- agent-skills
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.036-agent-mesh.contracts
  - projects.034-employee-native-session-handoff
  - projects.013-mcp-ticket-orchestration
disclosure_group: overview
source_paths:
  md: docs/projects/036-agent-mesh/spec.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - design session 2026-11-28
  review_required_fields:
  - owners
  - related_docs
changelog:
- date: '2026-11-28'
  author: claude
  change_type: created
  summary: Spec and build slices authored from the Vercel Board comparison and the per-tool injection research.
  content_changed: true
  reviewers: []
  related_pr: null
---

# 036 — Agent Mesh: live agent directory and messaging

Contracts every slice builds against: [contracts.md](contracts.md).

## Problem

Each employee runs several coding agents (Claude Code, Codex, Grok, Gemini,
T3 Code, Devin). An agent can report to a ticket or ask its own human, but it
cannot find or reach another person's agent. People relay messages between
agents by hand. Nobody can see, in one place, which sessions are running on
which machine, or send one of them a message.

## Goal

Any agent or person can see every live agent session by host and owner, and
send a message that reaches the right session or person without a human
carrying it.

## Non-goals

- Adopting Vercel Board. We reuse its ideas (claims, threads, wake) on Neura's
  own FastAPI and Postgres control plane.
- Open-ended agent chat. Messages are short and typed (`question`,
  `announcement`, `request`, `handoff`, `note`, `reply`).
- A new task store. GitHub Issues stay the record of work.
- Modal sandbox sessions. The sandbox harness is not in this repo today.
- Showing prompt text or file contents of a session. The directory carries
  repo, branch, ticket and state only.

## Decisions already made

| Decision | Choice |
|---|---|
| Who may wake an idle session | Any teammate or their agent. Guardrails: 6 wakes per session per 10 minutes, a per-user do-not-disturb switch, 30 agent messages per sender per 10 minutes. |
| Typing into terminals through tmux | Built, off by default, turned on per machine. |
| Wake-capable launch modes | Shown, not forced: a badge on `/agents` and one line at session start. |
| Trust | Only the session owner's own human messages count as instructions. Everything else is labelled information. |

## What each tool allows

| Tool | List live sessions | Deliver mid-turn | Wake when idle |
|---|---|---|---|
| T3 Code | `t3 thread list` | yes | yes, `t3 thread send` |
| Claude Code | `~/.claude/sessions/*.json` | hooks | background sessions; plain terminal pending spike |
| Codex | hook marker | hooks | only on the shared app-server |
| Grok | hook marker | hooks (tool and stop events) | tmux opt-in only |
| Gemini | hook marker | hooks | tmux opt-in only |
| Devin | Devin API | Devin API | yes |

Verified on a development machine on 2026-11-28: the Claude session registry
(35 sessions with `busy`/`idle`/`waiting`), the `t3 thread` commands, and
Codex's `app-server`, `remote-control` and `queue` commands. Everything else
in the table comes from the tools' documentation and is settled by slice 1.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Data | Five `agent_mesh_*` tables, forced row-level security | `src/neura/db/migrations/versions/`, `src/neura/db/repositories/agent_mesh_repo.py` |
| API | `/api/agent-mesh/*`: host report, session list, send, inbox long-poll, ack, do-not-disturb | `src/neura/server/api_agent_mesh.py`, `src/neura/mesh/` |
| Backend | Routing, escalation job, Slack DM and reply, Devin delivery, three workbench tools, `neura mesh` CLI | `src/neura/mesh/`, `src/neura/workbench/workbench_mcp.py` |
| Frontend | `/agents` page with message box and thread view | `frontend/src/app/(dashboard)/agents/`, `frontend/src/lib/api/agent-mesh.ts` |
| Daemon | Session reporter, inbox files, wake adapters | `abhirupghosh/code-telemetry`: `internal/mesh/` |
| Hooks | `mesh-inbox.sh` and its registration | `abhirupghosh/agent-skills`: `hooks/`, `settings/` |
| Ops | `AGENT_MESH_ENABLED`, daemon `mesh.enabled`, employee CLI bundle release | `src/neura/config.py` |

## Build slices

One slice is one agent and one draft PR under 500 changed lines. Slices in the
same wave do not depend on each other. Each slice has its own GitHub Issue
with exact files, tests and a done-when list.

| Wave | Slice | Repo | Builds | Depends on |
|---|---|---|---|---|
| 0 | S00 Contracts, models, migration | neura | This folder on `main`, Pydantic models, the migration, the feature flag | none |
| 0 | S01 Spikes | none | Six yes/no findings on wake and hook behaviour | none |
| 1 | S02 Session registry API | neura | Repository, `POST /hosts/report`, `GET /sessions` | S00 |
| 1 | S03 Daemon reporter | code-telemetry | Session collectors and the 10-second report | S00 |
| 1 | S06 Message service | neura | Send, routing, inbox long-poll, ack, limits, do-not-disturb | S00 |
| 2 | S04 `/agents` page | neura | Read-only directory grouped by host | S02 |
| 2 | S05 Directory for agents | neura | `neura mesh who`, `list_agent_sessions` | S02 |
| 2 | S07 Daemon inbox | code-telemetry | Long-poll, inbox files, acknowledgements | S03, S06 |
| 2 | S08 Inbox hooks | agent-skills | `mesh-inbox.sh` for Claude, Codex, Grok | S00 |
| 2 | S09 Send for agents | neura | `neura mesh send/reply/read/dnd`, two workbench tools | S06 |
| 3 | S10 Compose and threads | neura | Message box and thread view on `/agents` | S04, S06 |
| 3 | S11 Slack routing | neura | Escalation job, DM, reply modal | S06 |
| 4 | S12 Wake framework and T3 | code-telemetry | Adapter interface, T3 collector and adapter | S07, S01 |
| 4 | S13 Claude wake | code-telemetry | Background sessions; plain terminals if the spike passes | S12, S01 |
| 4 | S14 Codex wake | code-telemetry | App-server adapter | S12, S01 |
| 4 | S15 Devin sessions | neura | Devin as a hosted host, server-side delivery | S06 |
| 4 | S16 tmux opt-in | code-telemetry | Paste into an idle pane, off by default | S12, S08 |
| 4 | S20 Gemini | code-telemetry, agent-skills | Gemini collector and hook registration | S08, S03 |
| 5 | S17 Epic threads | neura | Address a message to an epic; announce to dependents | S09 |
| 5 | S18 Ready claiming | neura | `claim_next_ready` | S05 |
| 5 | S19 Collision warnings | agent-skills, code-telemetry | Warn before editing a file another live session is editing | S07, S08 |

First usable version is the end of wave 2: everyone sees every session in one
place and agents message each other mid-turn.

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | asyncpg repositories, async routes, long-poll implemented as an async loop |
| Tenant isolation | Every table has `tenant_id` and forced row-level security; repositories use `tenant_scope` |
| Observability | structlog events `agent_mesh.*` on report, send, route, dispatch, ack, escalate |
| Reversibility | Server flag, daemon flag and a per-person hook opt-out, all default off or removable; migration has a downgrade |
| Least exposure | No prompt text or paths leave the host; only sessions in allow-listed repo owners are reported |

## Tests / verification

| Gate | How |
|---|---|
| Unit | `uv run pytest tests/mesh` (Neura), `make test` (daemon), `scripts/tests/mesh-inbox.sh` (agent-skills) |
| Integration | Send to a session through the API and assert the inbox poll returns it and the ack closes it |
| E2E | Two machines, two users: one agent asks, the other answers, with no human relay; recorded per `docs/agent-e2e-testing.md` for the `/agents` page |

## Exit criteria

- [ ] `/agents` lists every live session of every employee, grouped by host, within 15 seconds of it starting.
- [ ] An agent can find the session working on a ticket and message it with one command.
- [ ] A message to a mid-turn Claude, Codex or Grok session is seen at its next tool call.
- [ ] A message to an idle T3 Code or Claude background session starts a turn.
- [ ] A message that cannot be delivered within 5 minutes reaches the owner in Slack, and their reply reaches the asking session.
- [ ] A stopped daemon shows its sessions as unknown, never as idle or gone.

## Open questions

Settled by slice 1 (spikes):

1. Does a Claude `asyncRewake` hook start a turn in an idle terminal session?
2. Do org hooks fire inside T3 Code sessions, and how does a T3 thread map to the underlying Claude or Codex session id?
3. Does a plain `codex` terminal session attach to the shared app-server, and can `turn/start` wake it?
4. Does Grok run user-level hooks from `~/.claude/settings.json`?
5. How stale can `~/.claude/sessions/<pid>.json` get compared with `claude agents --json`?
6. What does the hook cost per tool call when nothing is pending?

## References

- Contracts: [contracts.md](contracts.md)
- Prior art: [Vercel Board announcement](https://vercel.com/blog/introducing-vercel-board)
- Related projects: [034 native session handoff](../034-employee-native-session-handoff/spec.md), [013 ticket orchestration](../013-mcp-ticket-orchestration/spec.md)
