---
doc_id: projects.007-streaming
title: 007. Streaming (Claude Code & Codex CLI Agent Orchestrator)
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
human_summary: Per-issue technical spec for the CLI Agent Orchestrator (NEURA-348 to NEURA-366). Implements a Python orchestrator that spawns Claude Code and OpenAI Codex as child processes, streams JSON output in real time, manages session lifecycle (create/stop/resume/destroy), and surfaces everything through Slack threads, FastAPI endpoints, and the frontend dashboard.
machine_summary: "Streaming project spec covering the CLI Agent Orchestrator: ProcessManager (subprocess + 5-step kill + JSON line reader), Claude CLI builder + parser, Codex CLI builder + dual-protocol parser, AgentOrchestrator session lifecycle, MCP config manager, schema migration (9 columns on agent_sessions), session repository extensions, 7 REST endpoints + SSE, Slack CLIOutputRenderer, slash commands, CLICodingTaskFlow, frontend session UI + live streaming, test suite (90%+ coverage), PM2 deployment config. Pairs with project 006 (swarm coordination)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- streaming
- agents
- cli
- slack
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.006-orchestrator
  - architecture.agent-backends
  - architecture.flow-runner
disclosure_group: overview
source_paths:
  md: docs/projects/007-streaming/spec.md
  html: docs/projects/007-streaming/spec.html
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
  summary: Wrapped migrated /claude_code_and_codex_streaming_plan.md body in project-spec template (Problem / Goal / Non-goals / Scope / CONSTITUTION / Tests / Exit criteria / Open questions / References). Full per-issue technical reference (Waves 1-5, NEURA-348 to NEURA-366) preserved verbatim as implementation appendix.
  content_changed: true
  reviewers: []
  related_pr: null
order: 7
summary: Per-issue technical spec for the CLI Agent Orchestrator (NEURA-348 to NEURA-366) — process manager, CLI builders, orchestrator, MCP config, schema, API, Slack, flow, frontend, tests, deploy.
---

# 007. Streaming (Claude Code & Codex CLI Agent Orchestrator)

> **Companion HTML:** [spec.html](spec.html)
> **Companion project:** [006-orchestrator/spec.md](../006-orchestrator/spec.md) — swarm coordination layer (team composition, wave gates, file-ownership matrix).

## Problem

Today Neura's agent integration ships through the Anthropic SDK (`claude_agent_sdk_backend.py`) and the OpenRouter HTTP proxy (`openrouter_proxy.py`). Neither exposes the long-running, streaming, tool-call-rich behavior of Claude Code and OpenAI Codex CLIs — the two binaries developers actually use locally. Without a CLI orchestrator, Neura cannot:

- Run a Claude Code or Codex session as part of a Slack thread, with streaming tool calls visible in the thread message.
- Resume a session that was stopped or that lost its socket connection.
- Persist session state to the database so a refresh of the frontend dashboard recovers the live view.
- Surface a `/neura stop|resume|status` slash command in Slack against a specific session.
- Spawn multiple parallel sessions in isolated worktrees with clean lifecycle (`create_session` → `running` → `waiting`/`completed`/`failed` → `destroy_session`) and 5-step graceful shutdown.

This project is the per-issue technical spec that makes that real: 19 Linear issues across 5 waves and 5 agent lanes, implemented as the substrate that [project 006](../006-orchestrator/spec.md) coordinates.

## Goal

Ship a Python CLI Agent Orchestrator that spawns Claude Code and OpenAI Codex as child processes, streams their JSON output in real time, manages session lifecycle (create/stop/resume/destroy), and surfaces everything through Slack threads, FastAPI endpoints, and the frontend dashboard — 19 Linear issues (NEURA-348 to NEURA-366) across 5 waves.

## Non-goals

- **Swarm coordination** — team composition, wave gates, file-ownership matrix, communication protocol live in [project 006](../006-orchestrator/spec.md). This project owns per-issue technical spec only.
- **Replacing SDK-based agents.** `claude_agent_sdk_backend.py` and `openrouter_proxy.py` continue to serve in-process agent paths. The CLI orchestrator is the new long-running, streaming path; it does not retire the SDK paths.
- **Cross-machine session migration.** A session is bound to the host that spawned it for v1; clustered orchestrator is a future project.
- **Persistent worktree state beyond session lifetime.** Worktrees are torn down on `destroy_session`; long-term branch persistence is the responsibility of the calling flow.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Process | `ProcessManager` (subprocess + process-group isolation + 5-step kill + JSON line reader + stdin send + status callbacks) | `src/neura/agents/cli/process_manager.py` |
| Claude CLI | `ClaudeSpawnConfig`, `build_claude_args`, `compose_system_prompt`, typed `ClaudeMessage` union, `parse_claude_message` | `src/neura/agents/cli/claude_cli.py` |
| Codex CLI | `CodexSpawnConfig`, `build_codex_args`, `build_codex_env`, dual-protocol `parse_codex_message`, `find_codex_session_id` | `src/neura/agents/cli/codex_cli.py` |
| Orchestrator | `AgentOrchestrator` with `create_session` / `stop_session` / `resume_session` / `destroy_session`, `SessionMetadata` registry, output-callback wiring | `src/neura/agents/cli/orchestrator.py` |
| MCP config | Per-session MCP config file management (create / load project servers / cleanup) | `src/neura/agents/cli/mcp_config.py` |
| Worktree | Thread-safe locks, `sanitize_branch_name`, enriched return, hardened removal | `src/neura/git/worktree.py` |
| Schema | Migration adding 9 columns + 2 indexes to `agent_sessions` | `src/neura/db/migrations/versions/002_cli_orchestrator_fields.py` |
| Repository | 6 new query methods on `SessionRepository` | `src/neura/db/repositories/sessions.py` |
| API | 7 endpoints under `/api/v1/cli-sessions/` + SSE stream + `/health/orchestrator` | `src/neura/server/api.py` |
| Slack | `CLIOutputRenderer` (2-second throttle batching), `/neura stop|resume|status` slash commands | `src/neura/slack/cli_renderer.py`, `src/neura/server/adapters/slack.py` |
| Flow | `CLICodingTaskFlow` extending `FlowDefinition`, registered in `FlowRegistry` via bootstrap | `src/neura/flows/cli_coding_task.py`, `src/neura/bootstrap.py` |
| Frontend | Session list + detail pages, SSE consumer with tool-call cards, controls | `frontend/src/app/sessions/`, `frontend/src/components/` |
| Tests | 5 test files covering ProcessManager, Claude CLI, Codex CLI, Orchestrator, MCP config — 90%+ coverage target | `tests/test_cli_*.py` |
| Deploy | `ecosystem.config.js` with PATH + API key forwarding + graceful shutdown + `kill_timeout: 10000` | `ecosystem.config.js`, `scripts/deploy.sh` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Reversibility | Every Alembic migration ships an explicit `downgrade()`. Worktrees torn down on `destroy_session`. PM2 graceful shutdown sends SIGTERM and waits up to 10s before SIGKILL. |
| Idempotency | `agent_sessions.id` is the PK; status transitions are append-only via a single mutator; resume operates against a known session row rather than recreating one. |
| Async-first | `ProcessManager` uses `subprocess.Popen` + daemon threads for the synchronous CLI I/O boundary; all higher-level orchestration is `async def`. FastAPI routes are `async`; SSE stream is an `async` generator. |
| Tenant isolation | New `agent_sessions` columns inherit the table's tenant column. No new tenant-scoped tables. |
| Observability | Every `OutputEvent` is a JSON line on stderr (consumable by structlog). `agent_sessions` records state transitions. Slack renderer surfaces tool calls in real time. |
| Trust boundary | CLI processes never see Neura's session bearer tokens; only forwarded `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `CODEX_API_KEY` per PM2 env. |
| Failure containment | Process-group isolation (`preexec_fn=os.setsid`) ensures kill targets a process group; `pkill` fallback is the 5th step of the kill sequence; daemon threads exit cleanly on `_handle_exit`. |

## Tests / verification

| Gate | How |
|---|---|
| Unit (ProcessManager) | `tests/test_cli_process_manager.py` — mock Popen, kill 5-step sequence, stdout JSON parsing, `_handle_exit`, `send_input`, status callbacks |
| Unit (Claude CLI) | `tests/test_cli_claude.py` — `build_claude_args` all flag combos, `parse_claude_message` all types, `compose_system_prompt`, `PermissionMode` |
| Unit (Codex CLI) | `tests/test_cli_codex.py` — `build_codex_args`, `build_codex_env`, `parse_codex_message` both protocols, `find_codex_session_id` |
| Unit (Orchestrator) | `tests/test_cli_orchestrator.py` — `create_session`, `stop_session`, `destroy_session`, `resume_session` (mock PM + WM) |
| Unit (MCP config) | `tests/test_cli_mcp_config.py` — `create_mcp_config` (temp files), `load_project_mcp_servers`, `cleanup_mcp_config` |
| Coverage | `pytest tests/test_cli_*.py --cov=src/neura/agents/cli --cov-report=term-missing` ≥ 90% |
| Wave gates | See [project 006 Tests/verification](../006-orchestrator/spec.md#tests--verification) for the wave-gate contract (lint + format + import + regression) at every wave transition |
| E2E | Wave 4 manual verification: Slack mention → agent runs → output in thread |

## Exit criteria

- [x] All 19 Linear issues (NEURA-348 to NEURA-366) completed.
- [x] `src/neura/agents/cli/` exists with `process_manager.py`, `claude_cli.py`, `codex_cli.py`, `orchestrator.py`, `mcp_config.py`, `__init__.py`.
- [x] Migration `002_cli_orchestrator_fields` applied (9 columns + 2 indexes on `agent_sessions`).
- [x] `CLICodingTaskFlow` registered in `FlowRegistry`.
- [x] API exposes 7 endpoints under `/api/v1/cli-sessions/` + SSE stream + `/health/orchestrator`.
- [x] Slack renders streaming output via `CLIOutputRenderer` with 2-second throttle.
- [x] Slack slash commands (`/neura stop`, `/neura resume`, `/neura status`) registered and handled.
- [ ] 90%+ test coverage on `src/neura/agents/cli/` per `pytest --cov`.
- [ ] PM2 ecosystem has `kill_timeout: 10000`, PATH forwarding, and CLI API keys.
- [ ] Final PR from `worktree-claude_code_and_codex_streaming` to `main` merged.

## Open questions

1. **Codex protocol drift** — `parse_codex_message` handles two known protocols. If Codex CLI ships a third wire format, the parser's unknown-message fallback must surface a `ParseFailureEvent`; the alerting policy for that event is unresolved.
2. **SSE reconnection contract** — clients reconnect via `Last-Event-ID`; the server must replay events from a buffered ring. Buffer size and per-connection backpressure semantics are unresolved.
3. **Slack throttle in interactive mode** — the 2-second throttle is right for streaming tool calls; for interactive `WAITING` sessions (where Neura is asking a question and waiting for human input), faster updates may be needed. Tracked as a Wave 4 retrospective item.

## References

- ADR: [decisions/0002-agent-backend-choice.md](../../decisions/0002-agent-backend-choice.md) — agent backend choices (Claude SDK / Claude CLI / Codex / OpenRouter proxy).
- Companion project: [006-orchestrator/spec.md](../006-orchestrator/spec.md) — swarm coordination layer.
- Architecture: [architecture/agent-backends.md](../../architecture/agent-backends.md) — agent backend selection.
- Architecture: [architecture/flow-runner.md](../../architecture/flow-runner.md) — how `CLICodingTaskFlow` integrates with `FlowDefinition`.
- Linear epic: NEURA-348 to NEURA-366.
- Source: `src/neura/agents/cli/` (six files).

---

# Implementation appendix (verbatim per-issue spec)

The following sections are the original technical plan preserved verbatim from the migrated `/claude_code_and_codex_streaming_plan.md`. They are the per-issue authoritative reference for implementers and remain in this spec because the structured sections above intentionally summarize rather than replace them.

# Claude Code & Codex CLI Streaming — Implementation Plan

## Executive Summary

This plan implements a **Python CLI Agent Orchestrator** that spawns Claude Code and OpenAI Codex as child processes, streams their JSON output in real-time, manages session lifecycle (create/stop/resume/destroy), and surfaces everything through Slack threads, FastAPI endpoints, and the frontend dashboard.

**19 Linear issues (NEURA-348 → NEURA-366) across 5 waves, 5 agent lanes.**

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                     Entry Points                             │
│  Slack @mention  │  Linear webhook  │  REST API  │  Web UI  │
└───────┬──────────┴────────┬─────────┴─────┬──────┴────┬─────┘
        │                   │               │           │
        ▼                   ▼               ▼           ▼
┌─────────────────────────────────────────────────────────────┐
│               AgentOrchestrator (NEURA-353)                     │
│  create_session() │ stop_session() │ resume_session()         │
│  destroy_session() │ sessions: dict[str, SessionMetadata]     │
└───────┬──────────────────┬──────────────────┬───────────────┘
        │                  │                  │
        ▼                  ▼                  ▼
┌──────────────┐  ┌────────────────┐  ┌───────────────────────┐
│WorktreeManager│  │ ProcessManager │  │  CLI Command Builders │
│  (NEURA-348)    │  │   (NEURA-349)    │  │  Claude (NEURA-350)     │
│  create/remove│  │  spawn/kill/   │  │  Codex  (NEURA-351)     │
│  thread-safe  │  │  stream/input  │  │  build args, parse    │
└──────────────┘  └───────┬────────┘  └───────────────────────┘
                          │
                  ┌───────┴────────┐
                  │  OutputEvent   │
                  │  stream (JSON) │
                  └───────┬────────┘
                          │
        ┌─────────────────┼─────────────────┐
        ▼                 ▼                 ▼
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│CLIOutputRend.│  │ SSE endpoint │  │ DB persist   │
│  (NEURA-360)   │  │  (NEURA-359)   │  │  (NEURA-357)   │
│  → Slack     │  │  → Web UI    │  │  → MySQL     │
└──────────────┘  └──────────────┘  └──────────────┘
```

---

## Existing Codebase Touchpoints

### Files to Create (new)
```
src/neura/agents/cli/
  __init__.py                    # Package init, re-exports
  process_manager.py             # ProcessManager + status handlers
  claude_cli.py                  # ClaudeSpawnConfig, build/parse
  codex_cli.py                   # CodexSpawnConfig, build/parse
  orchestrator.py                # AgentOrchestrator (create/stop/resume/destroy)
  mcp_config.py                  # MCP config file management

src/neura/db/migrations/versions/
  002_cli_orchestrator_fields.py # Schema migration

src/neura/slack/
  cli_renderer.py                # CLIOutputRenderer for Slack

src/neura/flows/
  cli_coding_task.py             # CLICodingTaskFlow (E2E)

tests/
  test_cli_process_manager.py
  test_cli_claude.py
  test_cli_codex.py
  test_cli_orchestrator.py
  test_cli_mcp_config.py
```

### Files to Modify (existing)
```
src/neura/git/worktree.py        # Thread-safety, sanitization, enriched returns
src/neura/db/repositories/sessions.py  # New query methods
src/neura/server/api.py          # CLI session endpoints + SSE
src/neura/server/adapters/slack.py     # Slash commands
ecosystem.config.js              # PM2 config for CLI binaries
```

### Key Existing Patterns to Follow

| Pattern | Location | How We Use It |
|---------|----------|---------------|
| `FlowDefinition` ABC | `src/neura/flows/base.py` | `CLICodingTaskFlow` extends this |
| `SlackMessageRenderer` | `src/neura/slack/renderer.py` | `CLIOutputRenderer` follows same start→tool→complete pattern |
| `SubAgentRenderer` | `src/neura/slack/sub_agent_renderer.py` | Reuse 2-second throttle batching pattern |
| `CodingAgentProvider` ABC | `src/neura/agents/providers/base.py` | Reference for `SessionStatus`, `SessionHandle` types |
| `SessionRepository` | `src/neura/db/repositories/sessions.py` | Extend with CLI-specific query methods |
| `api_router` | `src/neura/server/api.py` | Add CLI session endpoints to existing router |
| `parse_slack_event()` | `src/neura/server/adapters/slack.py` | Extend for slash command parsing |
| Alembic migration pattern | `src/neura/db/migrations/versions/001_initial_schema.py` | Follow for `002_*` migration |
| `structlog.get_logger(__name__)` | Every module | Use consistently |
| `from __future__ import annotations` | Every module | Required in all new files |

---

## Wave 1 — Foundation (no blockers, all parallel)

All 5 issues can be worked simultaneously by different agents.

---

### NEURA-348 [infrastructure] Enhanced WorktreeManager

**File:** `src/neura/git/worktree.py` (extend existing)
**Lane:** infrastructure

#### Current State
The existing `WorktreeManager` (line 28-216) provides:
- `create_worktree(branch_name)` → returns `Path`
- `create_for_task(task)` → generates `feat/{issue_id}-{slug}` branch
- `remove_worktree(wt_path)` → force remove + shutil fallback
- `list_worktrees()` / `cleanup_stale()`
- Multi-repo API: `create_for_repo()`, `list_worktrees_for_repo()`

#### Changes Required

1. **Thread-safe locking** — add per-worktree `threading.Lock`:
```python
import threading

class WorktreeManager:
    def __init__(self, bare_path, worktrees_path):
        self._bare_path = bare_path
        self._worktrees_path = worktrees_path
        self._locks: dict[str, threading.Lock] = {}
        self._lock_guard = threading.Lock()

    def _get_lock(self, key: str) -> threading.Lock:
        with self._lock_guard:
            if key not in self._locks:
                self._locks[key] = threading.Lock()
            return self._locks[key]
```

2. **`sanitize_branch_name(raw: str) -> str`** — new static method:
   - Lowercase, spaces → hyphens, strip non-`[a-z0-9/-]`, collapse consecutive hyphens
   - Max 100 chars
   - Strip leading/trailing hyphens and slashes

3. **`_ensure_repo_has_commits(bare_path: Path)`** — new internal method:
   - Check `git rev-parse HEAD` in bare_path
   - If fails (empty repo), create initial empty commit:
     ```
     git -C <bare_path> commit --allow-empty -m "Initial commit"
     ```

4. **Enriched `create_worktree()` return** — change signature to return dict:
```python
async def create_worktree(self, branch_name: str) -> dict[str, Any]:
    """Returns: {worktree_path: Path, branch: str, base_commit: str, base_branch: str}"""
```
   - Capture `base_commit` via `git rev-parse HEAD` before creating
   - Capture `base_branch` from current HEAD ref
   - Sanitize branch_name before use

5. **Hardened `remove_worktree()`** — tolerate missing worktrees:
   - Wrap `git worktree remove` in try/except
   - Always attempt `shutil.rmtree` even if git command fails
   - Clean up `self._locks` entry

#### Backward Compatibility
The enriched return is a **breaking change** from `Path` to `dict`. Update callers:
- `CodingTaskFlow.execute()` (line 169): `worktree_path = (await worktree_mgr.create_worktree(...))["worktree_path"]`
- `CodexProvider.start_session()` — doesn't use WorktreeManager directly, no change needed

#### Tests (inline, verify in Wave 5)
- Thread-safety: spawn 10 concurrent `create_worktree()` calls, verify no race conditions
- `sanitize_branch_name`: test edge cases (unicode, long strings, special chars)
- Enriched return: verify all 4 fields present and correct
- `remove_worktree` on non-existent path: should not raise

---

### NEURA-349 [backend] CLI Process Manager

**Files:** `src/neura/agents/cli/__init__.py`, `src/neura/agents/cli/process_manager.py`
**Lane:** backend

#### Type Definitions
```python
import enum
from dataclasses import dataclass, field
from typing import Any, Callable

class SessionStatus(enum.StrEnum):
    INITIALIZING = "initializing"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    ERROR = "error"
    STOPPED = "stopped"

@dataclass
class OutputEvent:
    session_id: str
    type: str           # "json" | "stdout" | "stderr" | "exit"
    data: Any           # parsed JSON dict, raw string, or exit code
    timestamp: float    # time.time()

@dataclass
class ManagedProcess:
    session_id: str
    process: subprocess.Popen
    tool: str           # "claude" | "codex"
    cwd: str
    status: SessionStatus = SessionStatus.INITIALIZING
    agent_session_id: str | None = None
    started_at: float = 0.0
    output_callback: Callable[[OutputEvent], None] | None = None
    status_callback: Callable[[str, SessionStatus], None] | None = None
    _stdout_buffer: str = ""
```

#### ProcessManager Class
```python
class ProcessManager:
    def __init__(self):
        self._processes: dict[str, ManagedProcess] = {}

    def spawn(
        self,
        session_id: str,
        args: list[str],
        cwd: str,
        env: dict[str, str] | None = None,
        tool: str = "claude",
        output_callback: Callable | None = None,
        status_callback: Callable | None = None,
    ) -> ManagedProcess:
        """Spawn a CLI process with process group isolation."""
        # Key: preexec_fn=os.setsid for process group isolation
        # stdout=PIPE, stderr=PIPE, stdin=PIPE
        # Start reader threads for stdout and stderr
```

#### Kill Sequence (5-step, from Crystal)
```python
def kill(self, session_id: str) -> None:
    """5-step kill: SIGTERM → 200ms → SIGKILL → descendants → pkill"""
    managed = self._processes.get(session_id)
    if not managed:
        return
    proc = managed.process
    pgid = os.getpgid(proc.pid)

    # Step 1: SIGTERM to process group
    os.killpg(pgid, signal.SIGTERM)

    # Step 2: Wait 200ms
    time.sleep(0.2)

    # Step 3: SIGKILL if still alive
    if proc.poll() is None:
        os.killpg(pgid, signal.SIGKILL)

    # Step 4: Kill any orphan descendants
    # ps -o pid= --ppid <pid> | xargs kill -9
    try:
        result = subprocess.run(
            ["ps", "-o", "pid=", "--ppid", str(proc.pid)],
            capture_output=True, text=True, timeout=2
        )
        for pid_str in result.stdout.strip().split():
            os.kill(int(pid_str), signal.SIGKILL)
    except Exception:
        pass

    # Step 5: pkill fallback by session name
    subprocess.run(["pkill", "-9", "-f", session_id], capture_output=True)
```

#### Stdout Reader (JSON line parser)
```python
def _read_stdout(self, managed: ManagedProcess) -> None:
    """Line-buffered JSON parser running in a daemon thread."""
    while True:
        line = managed.process.stdout.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            data = json.loads(text)
            event = OutputEvent(
                session_id=managed.session_id,
                type="json",
                data=data,
                timestamp=time.time(),
            )
            if managed.output_callback:
                managed.output_callback(event)
        except json.JSONDecodeError:
            # Not JSON — emit as raw stdout
            event = OutputEvent(
                session_id=managed.session_id,
                type="stdout",
                data=text,
                timestamp=time.time(),
            )
            if managed.output_callback:
                managed.output_callback(event)
```

#### Other Methods
- `send_input(session_id, text)` — write to stdin (for WAITING sessions)
- `_read_stderr(managed)` — daemon thread, emits OutputEvent(type="stderr")
- `_handle_exit(managed)` — thread joining stdout/stderr readers, emits OutputEvent(type="exit"), maps exit_code to status

#### `__init__.py` Exports
```python
from neura.agents.cli.process_manager import (
    ManagedProcess,
    OutputEvent,
    ProcessManager,
    SessionStatus,
)
```

---

### NEURA-350 [backend] Claude CLI Command Builder & Message Parser

**File:** `src/neura/agents/cli/claude_cli.py`
**Lane:** backend

#### ClaudeSpawnConfig
```python
class PermissionMode(enum.StrEnum):
    DEFAULT = "default"
    PLAN = "plan"
    DANGEROUSLY_SKIP = "dangerously-skip-permissions"

@dataclass
class ClaudeSpawnConfig:
    prompt: str
    cwd: str
    model: str | None = None
    permission_mode: PermissionMode = PermissionMode.DANGEROUSLY_SKIP
    resume_session_id: str | None = None
    system_prompt_append: str | None = None
    mcp_config_path: str | None = None
    allowed_tools: list[str] | None = None
```

#### build_claude_args()
Exact argument order (matching Claude Code CLI spec):
```python
def build_claude_args(config: ClaudeSpawnConfig) -> list[str]:
    args = ["claude", "--verbose", "--output-format", "stream-json"]

    if config.model:
        args += ["--model", config.model]

    if config.permission_mode == PermissionMode.DANGEROUSLY_SKIP:
        args.append("--dangerously-skip-permissions")

    if config.resume_session_id:
        args += ["--resume", config.resume_session_id]

    args += ["-p", config.prompt]

    if config.mcp_config_path:
        args += ["--mcp-config", config.mcp_config_path]

    if config.system_prompt_append and not config.resume_session_id:
        args += ["--append-system-prompt", config.system_prompt_append]

    return args
```

**Critical:** System prompt only on fresh sessions (not resume).

#### compose_system_prompt()
```python
def compose_system_prompt(
    repo_full: str,
    task_description: str,
    extra_context: str = "",
) -> str:
    """Build system prompt for Claude Code CLI sessions."""
```

#### parse_claude_message()
Typed parser for all Claude stream-json message types:

| `type` field | Subtype | Python Type | Key Fields |
|---|---|---|---|
| `system` | `init` | `ClaudeInitMessage` | `session_id`, `tools`, `model` |
| `assistant` | — | `ClaudeAssistantMessage` | `message.content[]` (text/tool_use) |
| `user` | — | `ClaudeUserMessage` | `message.content[]` (tool_result) |
| `result` | — | `ClaudeResultMessage` | `result`, `is_error`, `duration_ms`, `cost_usd`, `session_id` |

```python
def parse_claude_message(data: dict) -> ClaudeMessage:
    """Route raw JSON to typed dataclass based on 'type' field."""
    msg_type = data.get("type", "")
    if msg_type == "system" and data.get("subtype") == "init":
        return ClaudeInitMessage(...)
    elif msg_type == "assistant":
        return ClaudeAssistantMessage(...)
    # ...
```

---

### NEURA-351 [backend] Codex CLI Command Builder & Dual-Protocol Parser

**File:** `src/neura/agents/cli/codex_cli.py`
**Lane:** backend

#### CodexSpawnConfig
```python
@dataclass
class CodexSpawnConfig:
    prompt: str
    cwd: str
    model: str = "gpt-5"
    sandbox_mode: str = "full-auto"  # "full-auto" | "suggest" | "auto-edit"
    reasoning_effort: str | None = None
    web_search: bool = False
    resume_session_id: str | None = None
```

#### build_codex_args()
```python
def build_codex_args(config: CodexSpawnConfig) -> list[str]:
    args = ["codex", "exec", "--json"]
    if config.model:
        args += ["-m", config.model]
    if config.sandbox_mode:
        args += ["-c", f"sandbox_mode={config.sandbox_mode}"]
    if config.resume_session_id:
        args.append(config.resume_session_id)  # positional, NOT --resume
    args.append(config.prompt)
    return args
```

**Critical:** Codex resume is a positional argument (session ID), not a flag.

#### build_codex_env()
```python
def build_codex_env(config: CodexSpawnConfig) -> dict[str, str]:
    """Forward API keys to Codex subprocess."""
    env = dict(os.environ)
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENROUTER_API_KEY"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env
```

#### Dual-Protocol Parser
Codex outputs two JSON protocols that must both be handled:

**Protocol A — msg-wrapper:**
```json
{"msg": {"type": "task_started", "session_id": "abc-123", ...}}
```

**Protocol B — item-based:**
```json
{"type": "message", "role": "assistant", "content": [...]}
```

```python
def parse_codex_message(data: dict) -> CodexMessage:
    """Handle both msg-wrapper and item-based protocols."""
    inner = data.get("msg", data)  # Unwrap if msg-wrapper
    msg_type = inner.get("type", "")
    # Route to typed dataclass...
```

#### find_codex_session_id()
```python
def find_codex_session_id(worktree_path: str) -> str | None:
    """Scan ~/.codex/sessions/*.jsonl for matching session by mtime+cwd."""
    sessions_dir = Path.home() / ".codex" / "sessions"
    if not sessions_dir.exists():
        return None
    # Sort by mtime descending, find first with matching cwd
    for jsonl in sorted(sessions_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        # Read last line, check if cwd matches
        ...
```

---

### NEURA-352 [database] Schema Migration for CLI Orchestrator

**File:** `src/neura/db/migrations/versions/002_cli_orchestrator_fields.py`
**Lane:** database

#### New Columns on `agent_sessions`

| Column | Type | Default | Nullable | Index |
|--------|------|---------|----------|-------|
| `agent_session_id` | VARCHAR(255) | — | YES | YES |
| `tool` | VARCHAR(20) | `'claude'` | NO | YES |
| `base_commit` | VARCHAR(40) | — | YES | — |
| `base_branch` | VARCHAR(255) | — | YES | — |
| `exit_code` | INT | — | YES | — |
| `total_cost_usd` | DECIMAL(10,6) | — | YES | — |
| `duration_ms` | INT | — | YES | — |
| `mcp_config_path` | VARCHAR(512) | — | YES | — |
| `resume_count` | INT | `0` | NO | — |

```python
revision = "002"
down_revision = "001"

def upgrade() -> None:
    op.add_column("agent_sessions", sa.Column("agent_session_id", sa.String(255), nullable=True))
    op.add_column("agent_sessions", sa.Column("tool", sa.String(20), nullable=False, server_default="claude"))
    op.add_column("agent_sessions", sa.Column("base_commit", sa.String(40), nullable=True))
    op.add_column("agent_sessions", sa.Column("base_branch", sa.String(255), nullable=True))
    op.add_column("agent_sessions", sa.Column("exit_code", sa.Integer, nullable=True))
    op.add_column("agent_sessions", sa.Column("total_cost_usd", sa.Numeric(10, 6), nullable=True))
    op.add_column("agent_sessions", sa.Column("duration_ms", sa.Integer, nullable=True))
    op.add_column("agent_sessions", sa.Column("mcp_config_path", sa.String(512), nullable=True))
    op.add_column("agent_sessions", sa.Column("resume_count", sa.Integer, nullable=False, server_default="0"))
    op.create_index("idx_agent_sessions_agent_sid", "agent_sessions", ["agent_session_id"])
    op.create_index("idx_agent_sessions_tool", "agent_sessions", ["tool"])

def downgrade() -> None:
    op.drop_index("idx_agent_sessions_tool")
    op.drop_index("idx_agent_sessions_agent_sid")
    for col in ("resume_count", "mcp_config_path", "duration_ms", "total_cost_usd",
                "exit_code", "base_branch", "base_commit", "tool", "agent_session_id"):
        op.drop_column("agent_sessions", col)
```

---

## Wave 2 — Core Logic (blocked by Wave 1)

5 issues, max 5 parallel agents.

---

### NEURA-353 [backend] Agent Orchestrator — Session Lifecycle

**File:** `src/neura/agents/cli/orchestrator.py`
**Lane:** backend | **Blocked by:** NEURA-348 (WorktreeManager), NEURA-349 (ProcessManager)

#### AgentOrchestrator Class
```python
class AgentOrchestrator:
    def __init__(
        self,
        worktree_manager: WorktreeManager,
        process_manager: ProcessManager,
        session_repo: SessionRepository | None = None,
    ):
        self._wt = worktree_manager
        self._pm = process_manager
        self._repo = session_repo
        self.sessions: dict[str, SessionMetadata] = {}

    async def create_session(
        self,
        prompt: str,
        tool: str = "claude",
        name: str = "",
        base_branch: str = "main",
        output_callback: Callable | None = None,
        status_callback: Callable | None = None,
    ) -> str:
        """Create a new CLI agent session.

        1. Sanitize name → branch
        2. Create worktree
        3. Build CLI args (Claude or Codex)
        4. Spawn process
        5. Track in self.sessions
        6. Return session_id
        """

    async def stop_session(self, session_id: str) -> None:
        """Kill the process, preserve worktree for debugging."""

    async def destroy_session(self, session_id: str) -> None:
        """Kill process + remove worktree."""
```

#### SessionMetadata
```python
@dataclass
class SessionMetadata:
    session_id: str
    tool: str
    name: str
    status: SessionStatus
    worktree_path: str
    branch: str
    base_commit: str
    base_branch: str
    agent_session_id: str | None = None
    mcp_config_path: str | None = None
    created_at: float = 0.0
    exit_code: int | None = None
    total_cost_usd: float | None = None
    duration_ms: int | None = None
```

#### Output Callback Wiring
The orchestrator's output callback captures `agent_session_id` from the first `system/init` (Claude) or `task_started` (Codex) event, storing it in `SessionMetadata` and persisting to DB.

---

### NEURA-354 [integration] Claude CLI Status Tracker

**File:** `src/neura/agents/cli/process_manager.py` (add method)
**Lane:** integration | **Blocked by:** NEURA-349 (ProcessManager), NEURA-350 (Claude parser)

#### Status Transition Logic
```python
def _handle_claude_status(self, managed: ManagedProcess, msg: dict) -> None:
    """Status transitions from Claude stream-json events."""
    parsed = parse_claude_message(msg)
    old_status = managed.status

    if isinstance(parsed, ClaudeInitMessage):
        managed.agent_session_id = parsed.session_id
        managed.status = SessionStatus.RUNNING

    elif isinstance(parsed, ClaudeAssistantMessage):
        if managed.status != SessionStatus.RUNNING:
            managed.status = SessionStatus.RUNNING

    elif msg.get("type") == "user":
        # Prompt/input message = agent is waiting
        managed.status = SessionStatus.WAITING

    elif isinstance(parsed, ClaudeResultMessage):
        managed.status = (
            SessionStatus.ERROR if parsed.is_error else SessionStatus.COMPLETED
        )

    # Only fire callback on actual status change
    if managed.status != old_status and managed.status_callback:
        managed.status_callback(managed.session_id, managed.status)
```

---

### NEURA-355 [integration] Codex CLI Status Tracker

**File:** `src/neura/agents/cli/process_manager.py` (add method)
**Lane:** integration | **Blocked by:** NEURA-349 (ProcessManager), NEURA-351 (Codex parser)

#### Status Transition Logic
```python
def _handle_codex_status(self, managed: ManagedProcess, msg: dict) -> None:
    """Status transitions from Codex JSON events."""
    inner = msg.get("msg", msg)  # Unwrap msg-wrapper protocol
    old_status = managed.status

    # Capture session_id from multiple possible paths
    for path in ("session_id", "sessionId"):
        sid = inner.get(path) or inner.get("payload", {}).get(path)
        if sid and _is_valid_uuid(sid):
            managed.agent_session_id = sid
            break

    msg_type = inner.get("type", "")
    if msg_type == "task_started":
        managed.status = SessionStatus.RUNNING
    elif msg_type == "task_complete":
        managed.status = SessionStatus.COMPLETED
    elif msg_type in ("error", "stream_error"):
        managed.status = SessionStatus.ERROR

    if managed.status != old_status and managed.status_callback:
        managed.status_callback(managed.session_id, managed.status)
```

---

### NEURA-356 [integration] MCP Config File Manager

**File:** `src/neura/agents/cli/mcp_config.py`
**Lane:** integration | **Blocked by:** NEURA-350 (Claude CLI references MCP config format)

```python
import json
import os
import threading
import time
from pathlib import Path

def create_mcp_config(
    session_id: str,
    project_mcp_servers: dict | None = None,
    custom_servers: dict | None = None,
) -> str:
    """Write /tmp/mcp-config-{session_id}.json. Returns path."""
    config = {"mcpServers": {}}
    if project_mcp_servers:
        config["mcpServers"].update(project_mcp_servers)
    if custom_servers:
        config["mcpServers"].update(custom_servers)
    path = f"/tmp/mcp-config-{session_id}.json"
    Path(path).write_text(json.dumps(config, indent=2))
    return path

def load_project_mcp_servers(project_path: str) -> dict:
    """Read MCP server configs from .mcp.json and ~/.claude.json."""
    servers = {}
    # 1. Project .mcp.json
    mcp_json = Path(project_path) / ".mcp.json"
    if mcp_json.exists():
        data = json.loads(mcp_json.read_text())
        servers.update(data.get("mcpServers", {}))
    # 2. Global ~/.claude.json
    global_claude = Path.home() / ".claude.json"
    if global_claude.exists():
        data = json.loads(global_claude.read_text())
        servers.update(data.get("mcpServers", {}))
    return servers

def cleanup_mcp_config(session_id: str) -> None:
    """Delete config file after 5-second delay in daemon thread."""
    def _delayed_delete():
        time.sleep(5)
        path = Path(f"/tmp/mcp-config-{session_id}.json")
        path.unlink(missing_ok=True)
    t = threading.Thread(target=_delayed_delete, daemon=True)
    t.start()
```

---

### NEURA-357 [database] Session Repository Extensions

**File:** `src/neura/db/repositories/sessions.py` (extend)
**Lane:** database | **Blocked by:** NEURA-352 (schema migration)

#### New Methods
```python
class SessionRepository(BaseRepository):
    # ... existing methods ...

    async def get_by_agent_session_id(self, agent_sid: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE agent_session_id = %s", (agent_sid,)
        )
        return rows[0] if rows else None

    async def update_agent_session_id(self, session_id: str, agent_sid: str) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET agent_session_id = %s WHERE id = %s",
            (agent_sid, session_id),
        )

    async def update_exit_info(
        self, session_id: str, exit_code: int, cost: float | None, duration: int | None
    ) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET exit_code = %s, total_cost_usd = %s, "
            f"duration_ms = %s WHERE id = %s",
            (exit_code, cost, duration, session_id),
        )

    async def increment_resume_count(self, session_id: str) -> None:
        """Atomic increment."""
        await self._execute(
            f"UPDATE {self.TABLE} SET resume_count = resume_count + 1 WHERE id = %s",
            (session_id,),
        )

    async def list_by_tool(self, tool: str) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE tool = %s ORDER BY created_at DESC",
            (tool,),
        )

    async def list_resumable(self) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE agent_session_id IS NOT NULL "
            "AND status IN ('completed', 'stopped') "
            "ORDER BY created_at DESC"
        )
```

---

## Wave 3 — Features (blocked by Wave 2)

4 issues, max 4 parallel agents.

---

### NEURA-358 [integration] Session Resume Logic

**File:** `src/neura/agents/cli/orchestrator.py` (add method)
**Lane:** integration | **Blocked by:** NEURA-353, NEURA-354, NEURA-355

#### resume_session()
```python
async def resume_session(self, session_id: str, prompt: str) -> str:
    """Resume a stopped/completed session with a new prompt.

    Claude: requires agent_session_id, passes via --resume UUID
    Codex: tries stored agent_session_id, fallback to filesystem scan,
           starts fresh if neither found
    """
    meta = self.sessions.get(session_id)
    if not meta:
        raise ValueError(f"Session {session_id} not found")

    if meta.tool == "claude":
        if not meta.agent_session_id:
            raise ValueError("Cannot resume Claude session without agent_session_id")
        config = ClaudeSpawnConfig(
            prompt=prompt,
            cwd=meta.worktree_path,
            resume_session_id=meta.agent_session_id,
        )
        args = build_claude_args(config)

    elif meta.tool == "codex":
        resume_id = meta.agent_session_id or find_codex_session_id(meta.worktree_path)
        config = CodexSpawnConfig(
            prompt=prompt,
            cwd=meta.worktree_path,
            resume_session_id=resume_id,  # None = fresh start
        )
        args = build_codex_args(config)

    # Re-spawn process in existing worktree
    managed = self._pm.spawn(
        session_id=session_id,
        args=args,
        cwd=meta.worktree_path,
        tool=meta.tool,
        output_callback=...,
        status_callback=...,
    )

    # Increment resume count in DB
    if self._repo:
        await self._repo.increment_resume_count(session_id)

    return session_id
```

---

### NEURA-359 [backend] FastAPI Endpoints for CLI Sessions

**File:** `src/neura/server/api.py` (extend)
**Lane:** backend | **Blocked by:** NEURA-353, NEURA-357

#### New Endpoints Under `/api/v1/cli-sessions/`
```python
cli_router = APIRouter(
    prefix="/api/v1/cli-sessions",
    tags=["cli-sessions"],
    dependencies=[Depends(rate_limit_dependency)],
)

# POST /                → create session
# GET /                 → list sessions (filterable by tool, status)
# GET /{id}             → get session detail
# POST /{id}/resume     → resume with new prompt
# POST /{id}/stop       → stop session
# DELETE /{id}          → destroy (kill + remove worktree)
# GET /{id}/stream      → SSE endpoint
```

#### Pydantic Models
```python
class CLISessionCreateRequest(BaseModel):
    prompt: str
    tool: str = "claude"      # "claude" | "codex"
    name: str = ""
    base_branch: str = "main"

class CLISessionResumeRequest(BaseModel):
    prompt: str

class CLISessionResponse(BaseModel):
    session_id: str
    tool: str
    name: str
    status: str
    branch: str
    base_branch: str
    base_commit: str
    worktree_path: str
    agent_session_id: str | None
    exit_code: int | None
    total_cost_usd: float | None
    duration_ms: int | None
    resume_count: int
    created_at: datetime

class CLISessionListResponse(BaseModel):
    sessions: list[CLISessionResponse]
    count: int
```

#### SSE Stream Endpoint
```python
@cli_router.get("/{session_id}/stream")
async def stream_cli_session(session_id: str) -> StreamingResponse:
    """Stream OutputEvents in real-time via SSE."""
    # Subscribe to output_callback from ProcessManager
    # Yield SSE frames: event: json\ndata: {...}\n\n
```

---

### NEURA-360 [integration] Slack Streaming Adapter

**File:** `src/neura/slack/cli_renderer.py` (new)
**Lane:** integration | **Blocked by:** NEURA-354, NEURA-355

#### CLIOutputRenderer
```python
class CLIOutputRenderer:
    """Renders CLI agent output events to Slack threads.

    Follows the same pattern as SlackMessageRenderer:
    start → tool calls → complete

    Uses 2-second throttle batching from SubAgentRenderer pattern.
    """

    def __init__(
        self,
        slack_client: SlackClient,
        channel: str,
        thread_ts: str,
    ):
        self._slack = slack_client
        self._channel = channel
        self._thread_ts = thread_ts
        self._message_ts: str | None = None
        self._text_buffer: list[str] = []
        self._last_flush: float = 0.0
        self._lock = asyncio.Lock()

    async def start(self, session_id: str, tool: str) -> None:
        """Post initial status message."""
        resp = await self._slack.post_message(
            channel=self._channel,
            text=f"Starting {tool} agent session `{session_id}`...",
            thread_ts=self._thread_ts,
        )
        self._message_ts = resp.get("ts")

    async def on_json_event(self, event: OutputEvent) -> None:
        """Route JSON events by type to appropriate Slack rendering."""
        data = event.data
        if not isinstance(data, dict):
            return

        msg_type = data.get("type", "")

        # Claude assistant text → update main message
        if msg_type == "assistant":
            content = data.get("message", {}).get("content", [])
            for block in content:
                if block.get("type") == "text":
                    self._text_buffer.append(block["text"])
                elif block.get("type") == "tool_use":
                    await self._post_thread_reply(
                        f"🔧 *{block['name']}*: `{json.dumps(block.get('input', {}))[:200]}`"
                    )

        # Claude tool result → thread reply
        elif msg_type == "user":
            content = data.get("message", {}).get("content", [])
            for block in content:
                if block.get("type") == "tool_result":
                    text = str(block.get("content", ""))[:1500]
                    await self._post_thread_reply(f"📋 {text}")

        # Codex exec_command → thread reply
        elif msg_type in ("exec_command_begin", "exec_command_end"):
            cmd = data.get("command", "")
            output = data.get("output", "")[:1000]
            await self._post_thread_reply(f"💻 `{cmd}`\n{output}")

        # Codex patch_apply → thread reply
        elif msg_type == "patch_apply":
            files = data.get("files", [])
            summary = ", ".join(f"`{f}`" for f in files[:5])
            await self._post_thread_reply(f"📝 Modified: {summary}")

        # Throttled flush of text buffer
        await self._maybe_flush_text()

    async def on_status_change(self, session_id: str, status: SessionStatus) -> None:
        """Update main message header with status."""
        if self._message_ts:
            emoji = {
                "running": "🔄", "waiting": "⏳", "completed": "✅",
                "error": "❌", "stopped": "⏹️",
            }.get(status, "❓")
            await self._slack.update_message(
                channel=self._channel,
                ts=self._message_ts,
                text=f"{emoji} Agent session `{session_id}` — {status}",
            )
```

---

### NEURA-361 [frontend] Session Management UI

**Lane:** frontend | **Blocked by:** NEURA-359

#### Components
```
frontend/src/app/sessions/
  page.tsx                        # Session list view
  [sessionId]/page.tsx            # Session detail view

frontend/src/components/
  session-table.tsx               # Data table with columns
  session-status-badge.tsx        # Color-coded status badges
  session-actions.tsx             # Stop/Resume/Destroy buttons
```

#### Status Badge Colors
| Status | Color | Icon |
|--------|-------|------|
| initializing | gray | spinner |
| running | blue | play |
| waiting | yellow | clock |
| completed | green | check |
| error | red | x |
| stopped | orange | pause |

#### API Integration
- Fetch via `GET /api/v1/cli-sessions/`
- Auto-refresh via SWR with 5-second polling
- SSE connection for live detail view

---

## Wave 4 — End-to-End (blocked by Wave 3)

3 issues, max 3 parallel agents.

---

### NEURA-362 [integration] E2E Flow: Slack → CLI Agent → Stream Back

**File:** `src/neura/flows/cli_coding_task.py` (new)
**Lane:** integration | **Blocked by:** NEURA-358, NEURA-359, NEURA-360

#### CLICodingTaskFlow
```python
class CLICodingTaskFlow(FlowDefinition):
    """End-to-end: Slack mention → worktree → CLI agent → stream → PR."""

    def __init__(
        self,
        orchestrator: AgentOrchestrator,
        github_client: GitHubClient,
        slack_client: SlackClient,
    ):
        self._orch = orchestrator
        self._github = github_client
        self._slack = slack_client

    @property
    def name(self) -> str:
        return "cli-coding-task"

    def matches(self, event: NormalizedEvent) -> bool:
        if event.source == "slack" and event.event_type == "app_mention":
            text = event.payload.get("text", "").lower()
            return any(kw in text for kw in ("implement", "build", "fix", "code", "write"))
        if event.source == "linear" and event.event_type == "issue":
            return event.action in ("created", "updated")
        return False

    async def execute(self, event: NormalizedEvent, context: dict) -> FlowResult:
        channel = event.payload.get("channel", "")
        thread_ts = event.payload.get("thread_ts")
        task_desc = event.payload.get("text", "")

        # 1. Post "Starting agent..." to Slack
        await self._slack.post_message(
            channel=channel,
            text="Starting CLI agent session...",
            thread_ts=thread_ts,
        )

        # 2. Create session (worktree + spawn)
        renderer = CLIOutputRenderer(self._slack, channel, thread_ts)
        session_id = await self._orch.create_session(
            prompt=task_desc,
            tool=context.get("tool", "claude"),
            name=task_desc[:40],
            output_callback=renderer.on_json_event,
            status_callback=renderer.on_status_change,
        )

        # 3. Wait for completion (ProcessManager handles async)
        # 4. On complete: git push, create PR
        # 5. Post PR link to Slack
        # 6. On error: post error summary, preserve worktree
```

**Key difference from existing `CodingTaskFlow`:** This flow uses CLI process spawning (subprocess.Popen) instead of the Claude Agent SDK Python API, enabling real-time JSON streaming to Slack.

---

### NEURA-363 [frontend] Live Streaming Display

**Lane:** frontend | **Blocked by:** NEURA-360, NEURA-361

#### Components
```
frontend/src/components/
  output-stream.tsx               # SSE consumer + renderer
  message-block.tsx               # Assistant text blocks
  tool-call-block.tsx             # Collapsible tool calls
  thinking-indicator.tsx          # Animated "thinking" dots
  cost-duration-counter.tsx       # Live cost/duration
  session-controls.tsx            # Stop/Resume with modals
```

#### SSE Integration
```typescript
const evtSource = new EventSource(`/api/v1/cli-sessions/${sessionId}/stream`);
evtSource.onmessage = (e) => {
  const event = JSON.parse(e.data);
  // Route to appropriate renderer
};
```

#### Features
- Auto-scroll with "scroll to bottom" indicator
- Stop button → `POST /stop` → immediate UI feedback
- Resume button → modal with prompt input → `POST /resume` → reconnect SSE
- Collapsible tool call cards
- Live cost/duration counters from `system.result`

---

### NEURA-364 [integration] Slack Slash Commands

**File:** `src/neura/server/adapters/slack.py` (extend)
**Lane:** integration | **Blocked by:** NEURA-358, NEURA-362

#### Commands
```
/neura stop [session-name]     → Find active session, call orchestrator.stop_session()
/neura resume [session-name] [prompt] → Find stopped session, call orchestrator.resume_session()
/neura status                  → List all active sessions with status
```

All respond with ephemeral messages (visible only to the invoking user).

#### Implementation
```python
def parse_slash_command(payload: dict) -> tuple[str, list[str]]:
    """Parse /neura <subcommand> [args...]"""
    text = payload.get("text", "").strip()
    parts = text.split(maxsplit=1)
    command = parts[0] if parts else ""
    args = parts[1:] if len(parts) > 1 else []
    return command, args
```

Register in Slack Bolt:
```python
@bolt.command("/neura")
async def handle_neura_command(ack, body, respond):
    await ack()
    command, args = parse_slash_command(body)
    if command == "stop":
        ...
    elif command == "resume":
        ...
    elif command == "status":
        ...
```

---

## Wave 5 — Tests & Deploy (blocked by Wave 4)

2 issues, max 2 parallel agents.

---

### NEURA-365 [backend] Test Suite

**Files:** 5 new test files in `tests/`
**Lane:** backend | **Blocked by:** NEURA-362

#### Test Files

| File | Tests |
|------|-------|
| `tests/test_cli_process_manager.py` | spawn (mock subprocess), kill (5-step), read_stdout (JSON parsing), _handle_exit, send_input |
| `tests/test_cli_claude.py` | build_claude_args (all flag combos), parse_claude_message (all types), compose_system_prompt |
| `tests/test_cli_codex.py` | build_codex_args, build_codex_env, parse_codex_message (both protocols), find_codex_session_id |
| `tests/test_cli_orchestrator.py` | create_session, stop_session, destroy_session, resume_session (mock ProcessManager + WorktreeManager) |
| `tests/test_cli_mcp_config.py` | create_mcp_config, load_project_mcp_servers, cleanup_mcp_config (temp files) |

#### Coverage Target
90%+ on `src/neura/agents/cli/`

#### Test Patterns (matching existing codebase)
```python
@pytest.fixture
def process_manager():
    return ProcessManager()

class TestProcessManagerSpawn:
    def test_spawn_creates_managed_process(self, process_manager, mocker):
        mock_popen = mocker.patch("subprocess.Popen")
        managed = process_manager.spawn(
            session_id="test-123",
            args=["claude", "--verbose", "-p", "hello"],
            cwd="/tmp/test",
        )
        assert managed.session_id == "test-123"
        assert managed.status == SessionStatus.INITIALIZING
```

---

### NEURA-366 [infrastructure] PM2 Config & Deployment

**Files:** `ecosystem.config.js` (extend), `scripts/deploy.sh`
**Lane:** infrastructure | **Blocked by:** NEURA-362

#### ecosystem.config.js Changes
```javascript
{
  name: "neura-api",
  // ... existing config ...
  env: {
    NODE_ENV: "production",
    LOG_LEVEL: "INFO",
    // Ensure CLI binaries are in PATH
    PATH: process.env.PATH + ":/home/ubuntu/.local/bin:/usr/local/bin",
    // Forward API keys for spawned CLI processes
    ANTHROPIC_API_KEY: process.env.ANTHROPIC_API_KEY,
    OPENAI_API_KEY: process.env.OPENAI_API_KEY,
    OPENROUTER_API_KEY: process.env.OPENROUTER_API_KEY,
    CODEX_API_KEY: process.env.CODEX_API_KEY,
  },
  // Graceful shutdown: send SIGTERM, wait 10s
  kill_timeout: 10000,
  shutdown_with_message: true,
  listen_timeout: 8000,
}
```

#### Health Check Endpoint
Add to `src/neura/server/api.py`:
```python
@api_router.get("/health/orchestrator")
async def orchestrator_health(request: Request):
    ctx = getattr(request.app.state, "ctx", None)
    orch = getattr(ctx, "orchestrator", None) if ctx else None
    if not orch:
        return {"status": "unavailable"}
    active = sum(1 for s in orch.sessions.values()
                 if s.status in (SessionStatus.RUNNING, SessionStatus.WAITING))
    return {"status": "ok", "active_sessions": active}
```

#### Graceful Shutdown
On SIGTERM in the FastAPI app, kill all managed processes:
```python
import signal

def _setup_graceful_shutdown(orchestrator: AgentOrchestrator):
    def handler(signum, frame):
        for sid in list(orchestrator.sessions):
            orchestrator._pm.kill(sid)
    signal.signal(signal.SIGTERM, handler)
```

---

## Dependency Graph (Visual)

```
Wave 1 (all parallel):
  NEURA-348 [infra]  WorktreeManager ─────────────────┐
  NEURA-349 [back]   ProcessManager ──────┬────────────┤
  NEURA-350 [back]   Claude CLI ─────┬────┤            │
  NEURA-351 [back]   Codex CLI ──┬───┤    │            │
  NEURA-352 [db]     Migration ──┤   │    │            │
                               │   │    │            │
Wave 2:                        │   │    │            │
  NEURA-357 [db]     Repo ext ←─┘   │    │            │
  NEURA-356 [integ]  MCP config ←───┘    │            │
  NEURA-354 [integ]  Claude status ←─────┤            │
  NEURA-355 [integ]  Codex status ←──────┘            │
  NEURA-353 [back]   Orchestrator ←───────────────────┘
                               │        │
Wave 3:                        │        │
  NEURA-358 [integ]  Resume ←───┴────────┤
  NEURA-359 [back]   API endpoints ←─────┤
  NEURA-360 [integ]  Slack stream ←──────┘
  NEURA-361 [front]  Session UI ←── NEURA-359
                               │
Wave 4:                        │
  NEURA-362 [integ]  E2E flow ←─┴── NEURA-358, NEURA-360
  NEURA-363 [front]  Live UI ←── NEURA-360, NEURA-361
  NEURA-364 [integ]  Slash cmds ←── NEURA-358, NEURA-362

Wave 5:
  NEURA-365 [back]   Tests ←── NEURA-362
  NEURA-366 [infra]  Deploy ←── NEURA-362
```

---

## Agent Lane Summary

| Lane | Issues | Wave Coverage | Agent Profile |
|------|--------|---------------|---------------|
| **infrastructure** | NEURA-348, NEURA-366 | Wave 1, 5 | Git, PM2, deployment |
| **backend** | NEURA-349, NEURA-350, NEURA-351, NEURA-353, NEURA-359, NEURA-365 | Wave 1-3, 5 | Python, subprocess, FastAPI |
| **database** | NEURA-352, NEURA-357 | Wave 1, 2 | Alembic, SQL, repositories |
| **integration** | NEURA-354, NEURA-355, NEURA-356, NEURA-358, NEURA-360, NEURA-362, NEURA-364 | Wave 2-4 | Wiring, status tracking, Slack |
| **frontend** | NEURA-361, NEURA-363 | Wave 3, 4 | Next.js, SSE, React |

---

## Commit Strategy

Each agent must commit frequently:
- **Every function** — commit after implementing each function
- **Every test** — commit after writing each test
- **Every config change** — commit after modifying configs

Commit message format: `feat(cli-orchestrator): <NEURA-XXX> <description>`

Example:
```
feat(cli-orchestrator): NEURA-349 add ProcessManager.spawn() with process group isolation
feat(cli-orchestrator): NEURA-349 add ProcessManager.kill() 5-step sequence
feat(cli-orchestrator): NEURA-349 add stdout JSON line reader thread
```

---

## Testing Gates Between Waves

| Gate | Requirement |
|------|-------------|
| Wave 1 → 2 | All Wave 1 tests pass, `uv run pytest tests/test_cli_*.py` |
| Wave 2 → 3 | Orchestrator can create + stop session (manual verification) |
| Wave 3 → 4 | API endpoints respond correctly, SSE streams events |
| Wave 4 → 5 | E2E: Slack mention → agent runs → output in thread |

---

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| Process group cleanup fails | pkill fallback (step 5 in kill sequence) |
| Claude CLI output format changes | Typed parser with unknown-message fallback |
| Codex dual-protocol confusion | msg-wrapper unwrap as first step in parser |
| Worktree creation race condition | Per-worktree threading locks |
| Slack rate limits during streaming | 2-second throttle batching (proven in SubAgentRenderer) |
| MCP config file leak | 5-second delayed cleanup in daemon thread |
| DB schema migration failure | Reversible downgrade() for all columns |
| SSE connection drops | Client-side reconnect with last-event-id |

---

## Final Deliverable

GitHub PR from `worktree-claude_code_and_codex_streaming` → `main` with all 19 issues linked.
