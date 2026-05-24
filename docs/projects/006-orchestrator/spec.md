---
doc_id: projects.006-orchestrator
title: 006. Agent-Swarm Orchestrator (CLI Agent Pipeline)
section: projects
type: spec
doc_kind: project_spec
status: in-progress
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 30d
human_summary: "Agent-swarm orchestration plan that ships the CLI Agent Orchestrator (NEURA-348 → NEURA-366): 19 issues across 5 waves implemented by a 6-agent swarm with isolated worktrees and lead-merged integration branch. Companion project: 007 (streaming) holds the per-issue technical spec."
machine_summary: "Orchestrator project spec covering the 19-issue CLI Agent Orchestrator buildout. Defines team composition (lead + 5 workers), branch/worktree strategy (isolated worker branches + lead-merged integration branch), 5-wave dependency-ordered execution, file-ownership matrix, quality gates between waves, communication protocol, and crash/test-failure recovery. Pairs with project 007 (per-issue technical streaming plan) and ADR-0002 (agent backend choice)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- orchestrator
- agents
- ci
related_docs:
  implements: []
  depends_on:
  - projects.007-streaming
  governed_by:
  - decisions.0002-agent-backend-choice
  - decisions.0011-prd-to-pr-orchestrator-subprocess
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.007-streaming
  - projects.011-prd-orchestration
  - architecture.flow-runner
disclosure_group: overview
source_paths:
  md: docs/projects/006-orchestrator/spec.md
  html: docs/projects/006-orchestrator/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-project-author
  change_type: updated
  summary: Refactored migrated /ORCHESTRATION_PLAN.md body into project-spec template (Problem / Goal / Non-goals / Scope / CONSTITUTION / Tests / Exit criteria / Open questions / References). Long-form runbook narrative is preserved in a Wave Runbook appendix for historical reference.
  content_changed: true
  reviewers: []
  related_pr: null
order: 6
summary: "Agent-swarm orchestration plan for the CLI Agent Orchestrator buildout — 19 issues, 5 waves, 6 agents, isolated worktrees, lead-merged integration branch."
---

# 006. Agent-Swarm Orchestrator (CLI Agent Pipeline)

> **Companion HTML:** [spec.html](spec.html)
> **Companion project:** [007-streaming/spec.md](../007-streaming/spec.md) — per-issue technical streaming plan.

## Problem

The CLI Agent Orchestrator buildout (19 Linear issues NEURA-348 → NEURA-366) spans six engineering lanes — infrastructure (worktree manager), backend (process manager + CLI builders + orchestrator + FastAPI), database (schema + repository), integration (status trackers + MCP config + flows + Slack), frontend (session UI + live streaming), and tests/deploy. A single agent serializing all 19 issues would saturate context and stretch wall-clock unnecessarily. A free-for-all of 6 agents touching `main` in parallel would produce unmergeable diffs in `process_manager.py`, `orchestrator.py`, and `api.py` (each modified by 2-3 lanes across waves).

What's needed is an explicit coordination contract: a team of 6 agents, each pinned to a lane, working in isolated git worktrees off a shared integration branch, with the lead agent owning all branch merges and conflict resolution, executing 5 dependency-ordered waves where each wave gate is a passing quality check.

## Goal

Ship all 19 Linear issues (NEURA-348 → NEURA-366) of the CLI Agent Orchestrator buildout via a 6-agent swarm executing 5 dependency-ordered waves, with every wave bounded by a passing lint + test + import gate before the next wave starts, and zero direct `main` pushes from any agent.

## Non-goals

- **Per-issue technical specs** — those live in [project 007](../007-streaming/spec.md). This project owns coordination only.
- **Generic agent-orchestration framework.** The team + wave structure is scoped to this 19-issue buildout. A reusable framework is a separate project (see [project 011 — prd-orchestration](../011-prd-orchestration/spec.md)).
- **Frontend tests.** Frontend test infrastructure stubs are tracked separately; Wave 5 covers Python test coverage only.
- **PM2 production runtime tuning.** Wave 5 includes the baseline `ecosystem.config.js`; production hardening (zero-downtime reloads, log rotation policy) is deferred.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Process layer | `ProcessManager` (subprocess spawn / kill 5-step / stdin / JSON line reader / status callbacks) | `src/neura/agents/cli/process_manager.py` |
| CLI builders | Claude Code + Codex command builders, dual-protocol message parsers | `src/neura/agents/cli/claude_cli.py`, `src/neura/agents/cli/codex_cli.py` |
| Orchestrator | `AgentOrchestrator` — `create_session`, `stop_session`, `resume_session`, `destroy_session`, `SessionMetadata` registry | `src/neura/agents/cli/orchestrator.py` |
| MCP config | Per-session MCP config file management | `src/neura/agents/cli/mcp_config.py` |
| Worktree | Thread-safe locks, `sanitize_branch_name`, enriched return, hardened removal | `src/neura/git/worktree.py` |
| Database | `agent_sessions` migration with 9 new columns + 2 indexes; 6 new repository query methods | `src/neura/db/migrations/versions/002_cli_orchestrator_fields.py`, `src/neura/db/repositories/sessions.py` |
| API | 7 new endpoints under `/api/v1/cli-sessions/` + SSE stream | `src/neura/server/api.py` |
| Slack | `CLIOutputRenderer` (throttled batching) + `/neura stop|resume|status` slash commands | `src/neura/slack/cli_renderer.py`, `src/neura/server/adapters/slack.py` |
| Flow | `CLICodingTaskFlow` extending `FlowDefinition` | `src/neura/flows/cli_coding_task.py` |
| Frontend | Session list + detail pages, live streaming SSE consumer with tool-call cards | `frontend/src/app/sessions/`, `frontend/src/components/` |
| Tests | 5 test files (process manager, claude, codex, orchestrator, mcp config) targeting 90%+ coverage | `tests/test_cli_*.py` |
| Deploy | PM2 ecosystem config with PATH + env forwarding + graceful shutdown | `ecosystem.config.js`, `scripts/deploy.sh` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Reversibility | Every wave is bounded by a passing quality gate; failing gates revert the merge to the prior integration commit. Worker branches are preserved per-wave for re-merge attempts. |
| No direct main pushes | All agents commit to lane branches (`cli/<lane>-agent`); only `lead` merges into the integration branch (`worktree-claude_code_and_codex_streaming`); only the final PR lands on `main`. |
| File ownership clarity | Section 7 of the orchestration plan maps every file to its primary author and any modifying lane per wave. No two agents author the same file in the same wave. |
| Conflict ownership | When two agents touch the same file across waves (`process_manager.py`, `orchestrator.py`, `api.py`), the lead detects conflicts during merge and resolves them — never asks workers to resolve merge conflicts. |
| Idempotency | Worker tasks are scoped to commit-after-each-function; restart of a crashed agent picks up from the latest commit on its lane branch, never re-runs completed work. |
| Tenant scope | New `agent_sessions` columns inherit the table's existing tenant column; no new tables, no RLS scope change. |
| Async-first | `ProcessManager` uses subprocess.Popen + daemon threads for I/O (CLI processes are synchronous binaries), but all higher-level orchestration is `async def` and integrates with the existing FastAPI / FlowDefinition async stack. |
| Observability | Every `OutputEvent` is JSON-line on stderr (consumable by structlog); `agent_sessions` records state transitions; Slack renderer surfaces tool calls in real time. |

## Team and wave structure

### Agents (team `cli-orchestrator-swarm`)

| Agent | Lane | Wave activity |
|---|---|---|
| `lead` | Coordinator | Active all waves (task creation, merges, quality gates, conflict resolution) |
| `infra-agent` | Infrastructure / git | Active waves 1, 5; idle waves 2-4 |
| `backend-agent` | Core Python modules | Active waves 1-3, 5; idle wave 4 |
| `db-agent` | Database / repositories | Active waves 1-2; idle waves 3-5 |
| `integration-agent` | Wiring / status / adapters | Active waves 2-4; idle waves 1, 5 |
| `frontend-agent` | Next.js UI components | Active waves 3-4; idle waves 1-2, 5 |

All worker agents use the `general-purpose` subagent type and operate in isolated git worktrees branching off `worktree-claude_code_and_codex_streaming`.

### Wave gates

```
Wave 1 (foundation) → gate → Wave 2 (core logic) → gate → Wave 3 (features) → gate →
Wave 4 (E2E)        → gate → Wave 5 (tests + deploy) → final gate → PR to main
```

Each wave gate runs:

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run python -c "from neura.agents.cli import ProcessManager, SessionStatus, OutputEvent"
uv run pytest tests/ -x --tb=short -q
# Wave 5 additionally: uv run pytest tests/test_cli_*.py --cov=src/neura/agents/cli --cov-report=term-missing  (target 90%+)
```

### Wave 1 — Foundation (no blockers)

| Owner | Issue | File |
|---|---|---|
| `infra-agent` | NEURA-348 | `src/neura/git/worktree.py` (thread locks + sanitize + enriched return + hardened remove) |
| `backend-agent` | NEURA-349 | `src/neura/agents/cli/process_manager.py` + `__init__.py` |
| `backend-agent` | NEURA-350 | `src/neura/agents/cli/claude_cli.py` |
| `backend-agent` | NEURA-351 | `src/neura/agents/cli/codex_cli.py` |
| `db-agent` | NEURA-352 | `src/neura/db/migrations/versions/002_cli_orchestrator_fields.py` |

### Wave 2 — Core logic

| Owner | Issue | File |
|---|---|---|
| `backend-agent` | NEURA-353 | `src/neura/agents/cli/orchestrator.py` (new) |
| `integration-agent` | NEURA-354 | `src/neura/agents/cli/process_manager.py` (add `_handle_claude_status`) |
| `integration-agent` | NEURA-355 | `src/neura/agents/cli/process_manager.py` (add `_handle_codex_status`) |
| `integration-agent` | NEURA-356 | `src/neura/agents/cli/mcp_config.py` (new) |
| `db-agent` | NEURA-357 | `src/neura/db/repositories/sessions.py` (6 new methods) |

### Wave 3 — Features

| Owner | Issue | File |
|---|---|---|
| `integration-agent` | NEURA-358 | `src/neura/agents/cli/orchestrator.py` (add `resume_session`) |
| `backend-agent` | NEURA-359 | `src/neura/server/api.py` (7 endpoints + SSE) |
| `integration-agent` | NEURA-360 | `src/neura/slack/cli_renderer.py` (new) |
| `frontend-agent` | NEURA-361 | `frontend/src/app/sessions/` (list + detail) |

### Wave 4 — End-to-end

| Owner | Issue | File |
|---|---|---|
| `integration-agent` | NEURA-362 | `src/neura/flows/cli_coding_task.py` (new) |
| `frontend-agent` | NEURA-363 | `frontend/src/components/` (SSE consumer + tool-call cards) |
| `integration-agent` | NEURA-364 | `src/neura/server/adapters/slack.py` (slash commands) |

### Wave 5 — Tests and deploy

| Owner | Issue | File |
|---|---|---|
| `backend-agent` | NEURA-365 | `tests/test_cli_*.py` (5 files, 90%+ coverage) |
| `infra-agent` | NEURA-366 | `ecosystem.config.js` + `scripts/deploy.sh` |

## File-conflict resolution protocol

Files touched by multiple agents across waves:

| File | Primary | Modifiers | Resolution |
|---|---|---|---|
| `process_manager.py` | `backend-agent` (W1) | `integration-agent` (W2) | W1 creates the file with the full class; W2 adds two new methods purely additively. No conflicts. |
| `orchestrator.py` | `backend-agent` (W2) | `integration-agent` (W3) | W2 creates the class; W3 adds `resume_session()` as a new method. No conflicts. |
| `api.py` | existing + `backend-agent` (W3) | n/a | W3 appends new router and endpoints; no modification of existing routes. |

If a conflict surfaces: lead detects during merge, lead resolves (never asks workers), lead notifies affected worker if their code was adjusted.

## Communication protocol

Workers report to lead after every task with: files changed, functions added, commits, tests added, blockers. Lead broadcasts wave-gate state via `SendMessage(type="broadcast")`. Lead sends `shutdown_request` to workers as their lane completes.

## Tests / verification

| Gate | How |
|---|---|
| Lint | `uv run ruff check src tests` — zero errors at every wave gate |
| Format | `uv run ruff format --check src tests` |
| Import | `from neura.agents.cli import ProcessManager, SessionStatus, OutputEvent` resolves |
| Regression | `uv run pytest tests/ -x --tb=short -q` — existing tests not broken at any wave gate |
| New module coverage | `uv run pytest tests/test_cli_*.py --cov=src/neura/agents/cli --cov-report=term-missing` ≥ 90% at Wave 5 gate |
| Integration | Importable: `from neura.agents.cli.orchestrator import AgentOrchestrator`; bootstrap registers `CLICodingTaskFlow` in `FlowRegistry`; API router includes `cli_router` endpoints |

## Exit criteria

- [x] All 19 Linear issues (NEURA-348 → NEURA-366) marked completed.
- [x] `src/neura/agents/cli/` exists with `process_manager.py`, `claude_cli.py`, `codex_cli.py`, `orchestrator.py`, `mcp_config.py`, `__init__.py`.
- [x] `src/neura/agents/cli/__init__.py` exports `ProcessManager`, `SessionStatus`, `OutputEvent`.
- [x] Migration `002_cli_orchestrator_fields` applied.
- [x] `CLICodingTaskFlow` registered in `FlowRegistry` via bootstrap.
- [ ] 90%+ test coverage on `src/neura/agents/cli/` measured by `pytest --cov`.
- [ ] `ecosystem.config.js` carries PATH + API key forwarding and graceful-shutdown configuration.
- [ ] Final PR from `worktree-claude_code_and_codex_streaming` → `main` passes CI lint + test gates.
- [ ] Linear epic closed with shipped status.

## Open questions

1. **Worker crash recovery quorum** — current protocol re-spawns a replacement agent with the same name and asks it to read existing code + task description. Open: should the replacement agent additionally read the prior agent's commit messages to understand intent? Decision deferred to Wave 1 retrospective.
2. **PM2 graceful-shutdown deadline** — Wave 5 specifies a baseline 5-step kill sequence (SIGTERM → 200ms → SIGKILL → descendants → pkill). Production deadline tuning lives in a follow-on hardening project.
3. **Frontend test runner** — `frontend/package.json` does not currently configure vitest or jest. Wave 5 frontend coverage stays at lint + typecheck only until a frontend test runner is selected.

## Wave runbook (historical detail)

The full agent-prompt templates, per-wave timing estimates, deadlock detection, and lead-agent step-by-step runbook (Phases 0-6) were preserved from the original `/ORCHESTRATION_PLAN.md`. Operators executing this swarm can find the load-bearing details in:

- Wave-by-wave runbook: Sections 1-12 of the original migrated plan (this file's git history prior to the docs-overhaul refactor).
- Per-issue technical spec: [007-streaming/spec.md](../007-streaming/spec.md).

If the swarm needs to be re-run (new buildout, different cohort of issues), reuse the team structure, wave-gate contract, and file-ownership matrix in this spec; reference the historical runbook for prompt scaffolding.

## References

- ADR: [decisions/0002-agent-backend-choice.md](../../decisions/0002-agent-backend-choice.md) — Claude SDK / Claude CLI / Codex / OpenRouter proxy backend choices.
- ADR: [decisions/0011-prd-to-pr-orchestrator-subprocess.md](../../decisions/0011-prd-to-pr-orchestrator-subprocess.md) — PRD-to-PR orchestrator subprocess pipeline (related framework).
- Companion project: [007-streaming/spec.md](../007-streaming/spec.md) — per-issue technical spec for the 19 Linear issues.
- Follow-on project: [011-prd-orchestration/spec.md](../011-prd-orchestration/spec.md) — generic PRD-to-PR orchestrator that extracts the reusable parts of this swarm.
- Architecture: [architecture/flow-runner.md](../../architecture/flow-runner.md) — how `CLICodingTaskFlow` integrates with the FlowDefinition pipeline.
- Linear epic: NEURA-348 → NEURA-366.
- Source: `src/neura/agents/cli/` (six files).
