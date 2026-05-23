---
doc_id: projects.006-orchestrator
title: 006. Orchestrator (PRD-to-PR Pipeline)
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Orchestrator project spec \u2014 absorbed from /ORCHESTRATION_PLAN.md during the docs overhaul (project 012)."
machine_summary: "Orchestrator project spec \u2014 absorbed from /ORCHESTRATION_PLAN.md during the docs overhaul (project 012)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- orchestrator
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: overview
source_paths:
  md: docs/projects/006-orchestrator/spec.md
  html: docs/projects/006-orchestrator/spec.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
---

# Agent Swarm Orchestration Plan

## Overview

This document is the **executable coordination blueprint** for a team of AI agents implementing the CLI Agent Orchestrator (19 issues, NEURA-348 → NEURA-366). It specifies team composition, agent assignments, communication protocols, merge strategy, quality gates, and wave-by-wave execution instructions.

**Reference:** [`claude_code_and_codex_streaming_plan.md`](./claude_code_and_codex_streaming_plan.md) for full technical specs per issue.

---

## 1. Team Composition

### Team Name: `cli-orchestrator-swarm`

| Agent Name | Role | Subagent Type | Tools | Primary Lane |
|------------|------|---------------|-------|-------------|
| **lead** | Team lead / coordinator | `general-purpose` | All | Orchestration |
| **infra-agent** | Infrastructure & Git | `general-purpose` | All | infrastructure |
| **backend-agent** | Core Python modules | `general-purpose` | All | backend |
| **db-agent** | Database & repositories | `general-purpose` | All | database |
| **integration-agent** | Wiring, status, adapters | `general-purpose` | All | integration |
| **frontend-agent** | Next.js UI components | `general-purpose` | All | frontend |

All worker agents use `general-purpose` type (needs file write/edit/bash access). Each agent operates in an **isolated git worktree** branching off `worktree-claude_code_and_codex_streaming`.

### Agent Lifecycle

```
lead spawns all 5 worker agents at Wave 1 start
  ├─ infra-agent    (active Waves 1, 5; idle Waves 2-4)
  ├─ backend-agent  (active Waves 1-3, 5; idle Wave 4)
  ├─ db-agent       (active Waves 1-2; idle Waves 3-5)
  ├─ integration-agent (active Waves 2-4; idle Waves 1, 5)
  └─ frontend-agent (active Waves 3-4; idle Waves 1-2, 5)

lead sends shutdown_request to all agents after Wave 5
```

---

## 2. Branch & Worktree Strategy

### Branch Hierarchy

```
main
 └── worktree-claude_code_and_codex_streaming   ← integration branch
      ├── cli/infra-agent       ← infra-agent works here
      ├── cli/backend-agent     ← backend-agent works here
      ├── cli/db-agent          ← db-agent works here
      ├── cli/integration-agent ← integration-agent works here
      └── cli/frontend-agent    ← frontend-agent works here
```

### Worktree Rules

1. **Lead** operates in the `worktree-claude_code_and_codex_streaming` worktree
2. Each worker agent gets its own worktree via `isolation: "worktree"` on the Task tool
3. Workers commit to their own branch frequently (every function, every test)
4. After each wave completes, **lead merges** all worker branches into `worktree-claude_code_and_codex_streaming`
5. Workers then rebase onto the updated integration branch before starting the next wave
6. **No agent directly pushes to `main`** — only lead merges into the integration branch

### Merge Protocol (executed by lead after each wave)

```bash
# Lead runs in worktree-claude_code_and_codex_streaming
git merge cli/infra-agent --no-ff -m "wave-N: merge infra-agent"
git merge cli/backend-agent --no-ff -m "wave-N: merge backend-agent"
git merge cli/db-agent --no-ff -m "wave-N: merge db-agent"
git merge cli/integration-agent --no-ff -m "wave-N: merge integration-agent"
git merge cli/frontend-agent --no-ff -m "wave-N: merge frontend-agent"

# Resolve any conflicts (lead is responsible)
# Run full test suite
uv run pytest tests/ -x --tb=short

# Signal workers to rebase
# (via SendMessage to each active worker)
```

---

## 3. Task List Structure

The lead creates the full task list upfront using `TaskCreate`. Each task maps 1:1 to a Linear issue. Dependencies are wired with `addBlockedBy`.

### Task IDs → Linear Issue Mapping

| Task ID | Linear | Issue Title | Owner | Wave |
|---------|--------|------------|-------|------|
| 1 | NEURA-348 | Enhanced WorktreeManager | infra-agent | 1 |
| 2 | NEURA-349 | CLI Process Manager | backend-agent | 1 |
| 3 | NEURA-350 | Claude CLI builder/parser | backend-agent | 1 |
| 4 | NEURA-351 | Codex CLI builder/parser | backend-agent | 1 |
| 5 | NEURA-352 | DB schema migration | db-agent | 1 |
| 6 | NEURA-353 | Agent Orchestrator | backend-agent | 2 |
| 7 | NEURA-354 | Claude status tracker | integration-agent | 2 |
| 8 | NEURA-355 | Codex status tracker | integration-agent | 2 |
| 9 | NEURA-356 | MCP config manager | integration-agent | 2 |
| 10 | NEURA-357 | Session repo extensions | db-agent | 2 |
| 11 | NEURA-358 | Session resume logic | integration-agent | 3 |
| 12 | NEURA-359 | FastAPI endpoints | backend-agent | 3 |
| 13 | NEURA-360 | Slack streaming adapter | integration-agent | 3 |
| 14 | NEURA-361 | Session management UI | frontend-agent | 3 |
| 15 | NEURA-362 | E2E flow | integration-agent | 4 |
| 16 | NEURA-363 | Live streaming UI | frontend-agent | 4 |
| 17 | NEURA-364 | Slack slash commands | integration-agent | 4 |
| 18 | NEURA-365 | Test suite | backend-agent | 5 |
| 19 | NEURA-366 | PM2 config & deploy | infra-agent | 5 |

### Dependency Wiring

```
Task 6  blockedBy: [1, 2]      # Orchestrator needs WorktreeManager + ProcessManager
Task 7  blockedBy: [2, 3]      # Claude status needs ProcessManager + Claude parser
Task 8  blockedBy: [2, 4]      # Codex status needs ProcessManager + Codex parser
Task 9  blockedBy: [3]         # MCP config needs Claude CLI (references config format)
Task 10 blockedBy: [5]         # Session repo needs schema migration
Task 11 blockedBy: [6, 7, 8]   # Resume needs Orchestrator + both status trackers
Task 12 blockedBy: [6, 10]     # API endpoints need Orchestrator + Session repo
Task 13 blockedBy: [7, 8]      # Slack streaming needs both status trackers
Task 14 blockedBy: [12]        # UI needs API endpoints
Task 15 blockedBy: [11, 12, 13] # E2E flow needs Resume + API + Slack streaming
Task 16 blockedBy: [13, 14]    # Live UI needs Slack streaming + Session UI
Task 17 blockedBy: [11, 15]    # Slash commands need Resume + E2E flow
Task 18 blockedBy: [15]        # Tests need E2E flow
Task 19 blockedBy: [15]        # Deploy needs E2E flow
```

---

## 4. Wave Execution — Detailed Runbook

---

### Wave 1 — Foundation (5 parallel agents, no blockers)

**Goal:** Build all foundational modules with zero cross-agent dependencies.

#### Agent Assignments

| Agent | Task | Files | Estimated Scope |
|-------|------|-------|-----------------|
| **infra-agent** | NEURA-348: WorktreeManager | `src/neura/git/worktree.py` (modify) | Add thread locks, sanitize_branch_name, enriched return, hardened remove |
| **backend-agent** | NEURA-349: ProcessManager | `src/neura/agents/cli/__init__.py` (new), `src/neura/agents/cli/process_manager.py` (new) | Full ProcessManager class with spawn, kill, readers, types |
| **backend-agent** | NEURA-350: Claude CLI | `src/neura/agents/cli/claude_cli.py` (new) | ClaudeSpawnConfig, build_claude_args, parse_claude_message |
| **backend-agent** | NEURA-351: Codex CLI | `src/neura/agents/cli/codex_cli.py` (new) | CodexSpawnConfig, build_codex_args, dual-protocol parser |
| **db-agent** | NEURA-352: Schema migration | `src/neura/db/migrations/versions/002_cli_orchestrator_fields.py` (new) | 9 new columns, 2 indexes |

#### Backend Agent Work Order (sequential within agent)

The backend-agent has 3 tasks in Wave 1. Execute in this order:
1. **NEURA-349** first — ProcessManager (types + class). Commit after each: types, spawn(), kill(), _read_stdout(), _read_stderr(), _handle_exit(), send_input()
2. **NEURA-350** second — Claude CLI. Depends on understanding ProcessManager types. Commit after each: PermissionMode, ClaudeSpawnConfig, build_claude_args(), compose_system_prompt(), message types, parse_claude_message()
3. **NEURA-351** third — Codex CLI. Same pattern as Claude. Commit after each: CodexSpawnConfig, build_codex_args(), build_codex_env(), message types, parse_codex_message(), find_codex_session_id()

#### Lead Actions During Wave 1

1. Create team via `TeamCreate`
2. Create all 19 tasks via `TaskCreate` with descriptions and `addBlockedBy` wiring
3. Spawn 5 worker agents, each in isolated worktrees
4. Assign Wave 1 tasks to agents via `TaskUpdate` (set owner)
5. Monitor progress — check `TaskList` periodically
6. When all 5 tasks marked `completed`:
   - Run quality gate (see Section 6)
   - Merge all branches into integration branch
   - Notify agents to start Wave 2

#### Wave 1 Completion Criteria

- [ ] `src/neura/agents/cli/__init__.py` exists and exports types
- [ ] `src/neura/agents/cli/process_manager.py` has ProcessManager with spawn/kill/read
- [ ] `src/neura/agents/cli/claude_cli.py` has build/parse functions
- [ ] `src/neura/agents/cli/codex_cli.py` has build/parse with dual-protocol support
- [ ] `src/neura/db/migrations/versions/002_cli_orchestrator_fields.py` has upgrade/downgrade
- [ ] `src/neura/git/worktree.py` has thread-safe locks and sanitize_branch_name
- [ ] `uv run ruff check src/neura/agents/cli/ src/neura/git/worktree.py` passes
- [ ] `uv run pytest tests/test_git_worktree.py` passes (existing tests not broken)

---

### Wave 2 — Core Logic (5 parallel agents, blocked by Wave 1)

**Goal:** Wire the foundation modules into the Orchestrator and status tracking.

#### Agent Assignments

| Agent | Task | Files | Notes |
|-------|------|-------|-------|
| **backend-agent** | NEURA-353: Orchestrator | `src/neura/agents/cli/orchestrator.py` (new) | Ties WorktreeManager + ProcessManager. Methods: create_session, stop_session, destroy_session |
| **integration-agent** | NEURA-354: Claude status | `src/neura/agents/cli/process_manager.py` (add method) | Add _handle_claude_status() to ProcessManager |
| **integration-agent** | NEURA-355: Codex status | `src/neura/agents/cli/process_manager.py` (add method) | Add _handle_codex_status() to ProcessManager |
| **integration-agent** | NEURA-356: MCP config | `src/neura/agents/cli/mcp_config.py` (new) | create_mcp_config, load_project_mcp_servers, cleanup |
| **db-agent** | NEURA-357: Session repo | `src/neura/db/repositories/sessions.py` (modify) | 6 new methods on SessionRepository |

#### File Conflict Risk: `process_manager.py`

**Problem:** Both backend-agent (NEURA-353 imports from it) and integration-agent (NEURA-354/355 add methods to it) touch `process_manager.py`.

**Resolution Protocol:**
1. backend-agent's NEURA-349 (Wave 1) creates the file with full ProcessManager class
2. After Wave 1 merge, integration-agent works on the merged version
3. integration-agent adds `_handle_claude_status()` and `_handle_codex_status()` as new methods — these are purely additive, no conflicts
4. backend-agent's NEURA-353 imports from process_manager.py but does NOT modify it — only creates new `orchestrator.py`

#### Integration Agent Work Order

1. **NEURA-354** first — Claude status handler (depends on understanding ProcessManager + Claude types)
2. **NEURA-355** second — Codex status handler (same pattern as Claude, reuse approach)
3. **NEURA-356** third — MCP config (independent, can start immediately but sequenced for focus)

#### Idle Agents

| Agent | Status | Action |
|-------|--------|--------|
| **infra-agent** | Idle | Waiting for Wave 5. Can assist with code review if needed. |
| **frontend-agent** | Idle | Waiting for Wave 3. Can start scaffolding component stubs. |

#### Wave 2 Completion Criteria

- [ ] `src/neura/agents/cli/orchestrator.py` has AgentOrchestrator with create/stop/destroy
- [ ] `process_manager.py` has _handle_claude_status() and _handle_codex_status()
- [ ] `src/neura/agents/cli/mcp_config.py` has all 3 functions
- [ ] `src/neura/db/repositories/sessions.py` has 6 new methods
- [ ] `uv run ruff check src/neura/agents/cli/ src/neura/db/` passes
- [ ] `uv run pytest tests/test_db_sessions_repo.py` passes (existing tests not broken)

---

### Wave 3 — Features (4 parallel agents, blocked by Wave 2)

**Goal:** Build user-facing features: resume logic, API, Slack streaming, UI.

#### Agent Assignments

| Agent | Task | Files | Notes |
|-------|------|-------|-------|
| **integration-agent** | NEURA-358: Resume logic | `src/neura/agents/cli/orchestrator.py` (add method) | Add resume_session() to AgentOrchestrator |
| **backend-agent** | NEURA-359: FastAPI endpoints | `src/neura/server/api.py` (modify) | Add cli_router with 7 endpoints |
| **integration-agent** | NEURA-360: Slack streaming | `src/neura/slack/cli_renderer.py` (new) | CLIOutputRenderer following SlackMessageRenderer pattern |
| **frontend-agent** | NEURA-361: Session UI | `frontend/src/app/sessions/` (new) | Session list + detail + components |

#### File Conflict Risk: `orchestrator.py`

**Problem:** integration-agent (NEURA-358) adds `resume_session()` to `orchestrator.py`, which backend-agent (NEURA-353) created in Wave 2.

**Resolution:** After Wave 2 merge, integration-agent works on the merged `orchestrator.py`. The addition is purely a new method — no existing code changes.

#### Integration Agent Work Order

1. **NEURA-358** — Resume logic (must be done before NEURA-360 starts consuming events with resume context)
2. **NEURA-360** — Slack streaming adapter (independent of 358 but sequenced for bandwidth)

#### Wave 3 Completion Criteria

- [ ] `orchestrator.py` has resume_session() method
- [ ] `src/neura/server/api.py` has 7 new endpoints under `/api/v1/cli-sessions/`
- [ ] `src/neura/slack/cli_renderer.py` has CLIOutputRenderer
- [ ] `frontend/src/app/sessions/` has list + detail pages
- [ ] `uv run ruff check src/neura/` passes
- [ ] `uv run pytest tests/test_api.py` passes (existing tests not broken)

---

### Wave 4 — End-to-End (3 parallel agents, blocked by Wave 3)

**Goal:** Wire everything into end-to-end flows.

#### Agent Assignments

| Agent | Task | Files | Notes |
|-------|------|-------|-------|
| **integration-agent** | NEURA-362: E2E flow | `src/neura/flows/cli_coding_task.py` (new) | CLICodingTaskFlow extending FlowDefinition |
| **frontend-agent** | NEURA-363: Live streaming UI | `frontend/src/components/` (new/modify) | SSE consumer, tool call cards, controls |
| **integration-agent** | NEURA-364: Slash commands | `src/neura/server/adapters/slack.py` (modify) | /neura stop, resume, status |

#### Integration Agent Work Order

1. **NEURA-362** first — E2E flow (this is the critical path; 364 depends on it)
2. **NEURA-364** second — Slash commands (depends on 362 being testable)

#### Idle Agents

| Agent | Status | Action |
|-------|--------|--------|
| **infra-agent** | Idle | Waiting for Wave 5. |
| **backend-agent** | Idle | Waiting for Wave 5. Can write preliminary test stubs. |
| **db-agent** | Idle | Done with all DB work. Available for code review or shutdown. |

#### Wave 4 Completion Criteria

- [ ] `src/neura/flows/cli_coding_task.py` has CLICodingTaskFlow
- [ ] `src/neura/server/adapters/slack.py` handles /neura stop|resume|status
- [ ] Frontend has live streaming components with SSE
- [ ] Flow registered in `bootstrap.py`
- [ ] `uv run ruff check src/neura/` passes

---

### Wave 5 — Tests & Deploy (2 parallel agents, blocked by Wave 4)

**Goal:** Full test coverage and production deployment config.

#### Agent Assignments

| Agent | Task | Files | Notes |
|-------|------|-------|-------|
| **backend-agent** | NEURA-365: Test suite | `tests/test_cli_*.py` (5 new files) | 90%+ coverage target |
| **infra-agent** | NEURA-366: PM2 + deploy | `ecosystem.config.js` (modify), `scripts/deploy.sh` | PATH, env, graceful shutdown |

#### Test File Breakdown (backend-agent)

| File | What to Test |
|------|-------------|
| `tests/test_cli_process_manager.py` | spawn (mock Popen), kill 5-step sequence, _read_stdout JSON parsing, _handle_exit, send_input, status callbacks |
| `tests/test_cli_claude.py` | build_claude_args all flag combos, parse_claude_message all types, compose_system_prompt, PermissionMode |
| `tests/test_cli_codex.py` | build_codex_args, build_codex_env, parse_codex_message dual-protocol, find_codex_session_id |
| `tests/test_cli_orchestrator.py` | create_session, stop_session, destroy_session, resume_session (mock PM + WM) |
| `tests/test_cli_mcp_config.py` | create_mcp_config (temp files), load_project_mcp_servers, cleanup_mcp_config |

#### Test Patterns to Follow

```python
# Match existing codebase patterns:
from __future__ import annotations
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

class TestProcessManagerSpawn:
    def test_spawn_creates_managed_process(self, mocker):
        mock_popen = mocker.patch("subprocess.Popen")
        mock_popen.return_value.pid = 12345
        pm = ProcessManager()
        managed = pm.spawn(session_id="t1", args=["claude"], cwd="/tmp")
        assert managed.session_id == "t1"
        assert managed.status == SessionStatus.INITIALIZING
```

#### Wave 5 Completion Criteria

- [ ] 5 test files created
- [ ] `uv run pytest tests/test_cli_*.py -v` all pass
- [ ] `uv run pytest tests/test_cli_*.py --cov=src/neura/agents/cli --cov-report=term-missing` shows 90%+ coverage
- [ ] `ecosystem.config.js` has PATH and API key forwarding
- [ ] `uv run ruff check src tests` passes
- [ ] `uv run ruff format --check src tests` passes

---

## 5. Communication Protocol

### Message Types Between Agents

| Scenario | From | To | Method | Content |
|----------|------|----|--------|---------|
| Task assignment | lead | worker | `SendMessage(type="message")` | "Start working on NEURA-XXX. Full spec in claude_code_and_codex_streaming_plan.md section [X]." |
| Task completion | worker | lead | `SendMessage(type="message")` + `TaskUpdate(status="completed")` | "NEURA-XXX complete. Files: [list]. Commits: [list]." |
| Blocked / need help | worker | lead | `SendMessage(type="message")` | "Blocked on NEURA-XXX: [reason]. Need [what]." |
| Wave gate passed | lead | all active workers | `SendMessage(type="broadcast")` | "Wave N complete. Merging branches. Stand by for rebase." |
| Rebase ready | lead | worker | `SendMessage(type="message")` | "Integration branch updated. Rebase your branch and start Wave N+1 tasks." |
| Conflict alert | lead | worker | `SendMessage(type="message")` | "Merge conflict in [file]. [Resolution instructions]." |
| Shutdown | lead | worker | `SendMessage(type="shutdown_request")` | "All work complete." |

### Progress Reporting

Workers **must** report to lead after completing each task:
```
NEURA-XXX complete.
Files changed: src/neura/agents/cli/process_manager.py
Functions added: spawn(), kill(), _read_stdout(), _read_stderr(), _handle_exit()
Commits: 6
Tests: N/A (Wave 5)
Issues: None
```

### Conflict Resolution Priority

When two agents modify the same file:
1. **Lead detects** during merge
2. **Lead resolves** — never ask workers to resolve merge conflicts
3. **Lead notifies** affected worker if their code was adjusted

---

## 6. Quality Gates

### Gate Between Every Wave

```bash
# 1. Lint check (must pass)
uv run ruff check src/neura/agents/cli/ src/neura/git/ src/neura/db/ src/neura/slack/ src/neura/flows/ src/neura/server/

# 2. Format check (must pass)
uv run ruff format --check src tests

# 3. Import check (must pass)
uv run python -c "from neura.agents.cli import ProcessManager, SessionStatus, OutputEvent"

# 4. Existing test regression (must pass)
uv run pytest tests/ -x --tb=short -q

# 5. New module tests (if available)
uv run pytest tests/test_cli_*.py -v  # Wave 5 only
```

### Gate Failure Protocol

1. Lead identifies failing check
2. Lead assigns fix to the responsible agent via `SendMessage`
3. Agent fixes, commits, reports back
4. Lead re-runs gate
5. Only proceed to next wave when ALL checks pass

---

## 7. File Ownership Matrix

Clear ownership prevents conflicts. **Bold** = primary author, *italic* = modifier in later wave.

| File | Wave 1 | Wave 2 | Wave 3 | Wave 4 | Wave 5 |
|------|--------|--------|--------|--------|--------|
| `cli/__init__.py` | **backend** | | | | |
| `cli/process_manager.py` | **backend** | *integration* | | | |
| `cli/claude_cli.py` | **backend** | | | | |
| `cli/codex_cli.py` | **backend** | | | | |
| `cli/orchestrator.py` | | **backend** | *integration* | | |
| `cli/mcp_config.py` | | **integration** | | | |
| `git/worktree.py` | **infra** | | | | |
| `db/migrations/.../002_*.py` | **db** | | | | |
| `db/repositories/sessions.py` | | **db** | | | |
| `server/api.py` | | | **backend** | | |
| `slack/cli_renderer.py` | | | **integration** | | |
| `flows/cli_coding_task.py` | | | | **integration** | |
| `server/adapters/slack.py` | | | | **integration** | |
| `frontend/src/app/sessions/*` | | | **frontend** | *frontend* | |
| `frontend/src/components/*` | | | **frontend** | *frontend* | |
| `tests/test_cli_*.py` | | | | | **backend** |
| `ecosystem.config.js` | | | | | **infra** |

**Rule:** If an agent needs to modify a file owned by another agent in the same wave, they must coordinate via the lead. The lead sequences the work or resolves the conflict during merge.

---

## 8. Error Handling & Recovery

### Agent Crash Recovery

If a worker agent crashes or becomes unresponsive:
1. Lead checks `TaskList` for in-progress tasks
2. Lead spawns a **replacement agent** with the same name
3. Replacement reads the task description from `TaskGet`
4. Replacement reads existing code in the worktree to understand progress
5. Replacement continues from where the previous agent left off

### Test Failure Recovery

If existing tests break after a wave merge:
1. Lead runs `uv run pytest tests/ -x --tb=long` to identify the failure
2. Lead assigns the fix to the agent whose code caused the regression
3. Agent fixes, commits, lead re-merges and re-tests

### Deadlock Detection

If no tasks can progress because all remaining tasks are blocked:
1. Lead reviews the dependency graph
2. Identifies the blocking task and assigns it highest priority
3. Reassigns idle agents to help unblock

---

## 9. Lead Agent Runbook (Step-by-Step)

This is the exact sequence the lead agent follows.

### Phase 0: Setup

```
1. TeamCreate(team_name="cli-orchestrator-swarm")
2. Read claude_code_and_codex_streaming_plan.md for full specs
3. TaskCreate × 19 (all issues with descriptions, activeForm)
4. TaskUpdate × dependencies (wire addBlockedBy for all 19 tasks)
```

### Phase 1: Wave 1 Launch

```
5. Spawn infra-agent (Task tool, isolation: "worktree", team_name)
   Prompt: "You are infra-agent. Work on NEURA-348..."
6. Spawn backend-agent (Task tool, isolation: "worktree", team_name)
   Prompt: "You are backend-agent. Work on NEURA-349, NEURA-350, NEURA-351 in order..."
7. Spawn db-agent (Task tool, isolation: "worktree", team_name)
   Prompt: "You are db-agent. Work on NEURA-352..."
8. Assign tasks: TaskUpdate(owner="infra-agent") for task 1,
                 TaskUpdate(owner="backend-agent") for tasks 2,3,4,
                 TaskUpdate(owner="db-agent") for task 5
9. Wait for all 5 tasks to be completed (monitor TaskList)
```

### Phase 2: Wave 1 → Wave 2 Transition

```
10. Run quality gate (lint, format, imports, tests)
11. Merge all worker branches into integration branch
12. Broadcast: "Wave 1 complete. Rebase your branches."
13. Spawn integration-agent (Task tool, isolation: "worktree", team_name)
    Prompt: "You are integration-agent. Work on NEURA-354, NEURA-355, NEURA-356..."
14. Assign Wave 2 tasks:
    - backend-agent → task 6 (NEURA-353)
    - integration-agent → tasks 7, 8, 9 (NEURA-354, 355, 356)
    - db-agent → task 10 (NEURA-357)
15. Wait for all 5 tasks completed
```

### Phase 3: Wave 2 → Wave 3 Transition

```
16. Run quality gate
17. Merge all worker branches
18. Broadcast: "Wave 2 complete. Rebase."
19. Spawn frontend-agent (Task tool, isolation: "worktree", team_name)
    Prompt: "You are frontend-agent. Work on NEURA-361..."
20. Assign Wave 3 tasks:
    - integration-agent → tasks 11, 13 (NEURA-358, 360)
    - backend-agent → task 12 (NEURA-359)
    - frontend-agent → task 14 (NEURA-361)
21. Send shutdown_request to db-agent (all DB work done)
22. Wait for all 4 tasks completed
```

### Phase 4: Wave 3 → Wave 4 Transition

```
23. Run quality gate
24. Merge all worker branches
25. Broadcast: "Wave 3 complete. Rebase."
26. Assign Wave 4 tasks:
    - integration-agent → tasks 15, 17 (NEURA-362, 364; sequential)
    - frontend-agent → task 16 (NEURA-363)
27. Wait for all 3 tasks completed
```

### Phase 5: Wave 4 → Wave 5 Transition

```
28. Run quality gate
29. Merge all worker branches
30. Broadcast: "Wave 4 complete. Rebase."
31. Assign Wave 5 tasks:
    - backend-agent → task 18 (NEURA-365: test suite)
    - infra-agent → task 19 (NEURA-366: PM2 + deploy)
32. Send shutdown_request to integration-agent and frontend-agent
33. Wait for 2 tasks completed
```

### Phase 6: Finalization

```
34. Run final quality gate (full test suite + coverage report)
35. Merge all remaining branches
36. Final lint + format check on entire codebase
37. Send shutdown_request to backend-agent and infra-agent
38. Verify all tasks completed in TaskList
39. Create summary commit on integration branch
40. TeamDelete to clean up
```

---

## 10. Agent Prompt Templates

### Worker Agent Spawn Prompt (Template)

```
You are {agent_name} on team cli-orchestrator-swarm.

## Your Role
You implement code for the {lane} lane of the CLI Agent Orchestrator.

## Your Current Tasks
{task_list_with_descriptions}

## Working Rules
1. Read the full spec in claude_code_and_codex_streaming_plan.md before writing any code
2. Follow ALL conventions in CLAUDE.md (from __future__ import annotations, structlog, etc.)
3. Commit after EVERY function and EVERY test file
4. Commit messages: feat(cli-orchestrator): NEURA-XXX description
5. Mark each task as in_progress when you start, completed when done
6. Report completion to lead via SendMessage with files changed and functions added
7. If blocked, message lead immediately — do not wait
8. Run `uv run ruff check` and `uv run ruff format` before marking any task complete
9. Do NOT modify files outside your ownership (see ORCHESTRATION_PLAN.md Section 7)
10. When you finish all your current wave tasks, go idle and wait for next assignment

## Existing Codebase Context
- Error hierarchy: src/neura/errors.py (NeuraError, AgentError, ProviderError, etc.)
- Agent types: src/neura/agents/providers/base.py (SessionStatus, CodingTask, SessionHandle)
- Worktree: src/neura/git/worktree.py (WorktreeManager, WorktreeInfo)
- Slack renderer: src/neura/slack/renderer.py (SlackMessageRenderer pattern)
- Sub-agent renderer: src/neura/slack/sub_agent_renderer.py (throttle batching pattern)
- DB sessions repo: src/neura/db/repositories/sessions.py (BaseRepository pattern)
- Flow base: src/neura/flows/base.py (FlowDefinition, FlowResult, NormalizedEvent)
- API router: src/neura/server/api.py (api_router, rate_limit_dependency)
- Bootstrap: src/neura/bootstrap.py (AppContext, create_app_context)
```

### Backend Agent Specific Prompt (Wave 1)

```
You are backend-agent on team cli-orchestrator-swarm.

## Wave 1 Tasks (do in order)

### Task 1: NEURA-349 — CLI Process Manager
File: src/neura/agents/cli/process_manager.py (new)
Also: src/neura/agents/cli/__init__.py (new)

Create the ProcessManager class with:
- Types: SessionStatus (StrEnum), OutputEvent (dataclass), ManagedProcess (dataclass)
- spawn() — subprocess.Popen with preexec_fn=os.setsid for process group isolation
- kill() — 5-step: SIGTERM → 200ms → SIGKILL → descendants → pkill
- _read_stdout() — daemon thread, JSON line parser with fallback to raw
- _read_stderr() — daemon thread, raw lines
- _handle_exit() — thread join, emit exit event, map exit_code to status
- send_input() — write to stdin for WAITING sessions

Commit after each function.

### Task 2: NEURA-350 — Claude CLI builder/parser
File: src/neura/agents/cli/claude_cli.py (new)

Create:
- PermissionMode enum (DEFAULT, PLAN, DANGEROUSLY_SKIP)
- ClaudeSpawnConfig dataclass
- build_claude_args(config) → list[str] (exact arg order per spec)
- compose_system_prompt(repo_full, task_description, extra_context)
- ClaudeMessage types (ClaudeInitMessage, ClaudeAssistantMessage, etc.)
- parse_claude_message(data) → ClaudeMessage

### Task 3: NEURA-351 — Codex CLI builder/parser
File: src/neura/agents/cli/codex_cli.py (new)

Create:
- CodexSpawnConfig dataclass
- build_codex_args(config) → list[str]
- build_codex_env(config) → dict[str, str]
- CodexMessage types
- parse_codex_message(data) → CodexMessage (handle BOTH protocols)
- find_codex_session_id(worktree_path) → str | None

See claude_code_and_codex_streaming_plan.md for full specs on each.
```

---

## 11. Timing Estimates (Waves)

| Wave | Parallel Agents | Approx Turns per Agent | Expected Duration |
|------|-----------------|----------------------|-------------------|
| 1 | 3 active (5 tasks) | backend: 30-40, infra: 15-20, db: 10-15 | Backend is bottleneck |
| 2 | 3 active (5 tasks) | integration: 25-30, backend: 20-25, db: 10-15 | Integration is bottleneck |
| 3 | 4 active (4 tasks) | All balanced: 15-20 each | Parallel, balanced |
| 4 | 2 active (3 tasks) | integration: 25-30, frontend: 15-20 | Integration is bottleneck |
| 5 | 2 active (2 tasks) | backend: 25-30, infra: 10-15 | Backend (tests) is bottleneck |

**Critical path:** backend-agent (Waves 1-3, 5) → integration-agent (Waves 2-4) → backend-agent (Wave 5)

---

## 12. Final Deliverable Checklist

Before creating the PR from `worktree-claude_code_and_codex_streaming` → `main`:

### Code Completeness
- [ ] All 19 tasks marked completed in task list
- [ ] All new files exist per file map
- [ ] All existing files modified per spec

### Quality
- [ ] `uv run ruff check src tests` — zero errors
- [ ] `uv run ruff format --check src tests` — zero changes needed
- [ ] `uv run pytest tests/ -v` — all tests pass
- [ ] `uv run pytest tests/test_cli_*.py --cov=src/neura/agents/cli --cov-report=term-missing` — 90%+ coverage

### Integration
- [ ] `from neura.agents.cli import ProcessManager, SessionStatus, OutputEvent` works
- [ ] `from neura.agents.cli.orchestrator import AgentOrchestrator` works
- [ ] `from neura.agents.cli.claude_cli import build_claude_args, parse_claude_message` works
- [ ] `from neura.agents.cli.codex_cli import build_codex_args, parse_codex_message` works
- [ ] Bootstrap registers CLICodingTaskFlow in FlowRegistry
- [ ] API router includes cli_router endpoints

### Documentation
- [ ] All modules have module-level docstrings
- [ ] All public functions have docstrings with type hints
- [ ] Linear issues referenced in NEURA-XXX comments where appropriate
