---
doc_id: decisions.0011-prd-to-pr-orchestrator-subprocess
title: 0011. PRD-to-PR Orchestrator — Subprocess Pipeline
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: The PRD-to-PR orchestrator runs a Claude Code subprocess with --output-format=stream-json
  inside a per-PRD git worktree. Each line of stream-json is one durable event (tool
  call, message, status), persisted live so an operator can watch the session and
  replay it after the fact. Subprocess isolation contains crashes and lets the orchestrator
  survive an upgrade of Neura itself.
machine_summary: scripts/run-prd.sh creates a worktree at feat/prd-<slug>, copies
  the PRD in, and invokes src/neura/orchestrator/prd_runner.py which spawns claude
  code via asyncio.create_subprocess_exec with --output-format stream-json. Each stdout
  line is parsed as an event and persisted to the orchestrator_runs table. GRACEFUL_SHUTDOWN_SECONDS=0.2
  SIGTERM grace; SIGKILL on timeout. PRDResult dataclass returns session_id + success.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- orchestrator
- agents
- git
related_docs:
  implements: []
  depends_on:
  - decisions.0002-agent-backend-choice
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: decisions
source_paths:
  md: docs/decisions/0011-prd-to-pr-orchestrator-subprocess.md
  html: docs/decisions/0011-prd-to-pr-orchestrator-subprocess.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — PRD-to-PR pipeline runs Claude Code as a subprocess
    in a per-PRD worktree with stream-json for live tracking and crash isolation.
  content_changed: true
  reviewers: []
  related_pr: null
order: 110
summary: Architecture decision — PRD-to-PR orchestrator runs Claude Code subprocess
  in a per-PRD worktree with stream-json for live tracking.
---

# 0011. PRD-to-PR Orchestrator — Subprocess Pipeline

> **Companion HTML:** [0011-prd-to-pr-orchestrator-subprocess.html](0011-prd-to-pr-orchestrator-subprocess.html)

- Status: accepted
- Decision date: 2026-Q2 (commit `fc69f0b` — "feat(orchestrator): add autonomous PRD-to-PR pipeline with live streaming")
- Deciders: @abhirup
- Historical ticket: none
- Shipped surface: `scripts/run-prd.sh`, `src/neura/orchestrator/prd_runner.py`

## Context

The `/run-prd <prd-file>` workflow turns a Markdown PRD into a merged PR with no human-in-the-loop steps: parse the PRD, plan, implement phases, push commits, open a PR, and pursue Greptile feedback until merged. The execution requirements are unusual for a FastAPI app:

- **Long-running.** A PRD run can take 30–60+ minutes end-to-end. Holding a FastAPI request open for that duration is hostile to Railway's HTTP timeout and to the operator who wants to disconnect their browser.
- **Crash-isolated.** A buggy agent turn must not take down Neura's API. The blast radius of a runaway loop or memory leak must be contained.
- **Replayable.** When something goes wrong, the operator needs a turn-by-turn log of what the agent saw and did. Reconstructing from FastAPI request logs is not enough.
- **Survives Neura upgrades.** A redeploy of Neura mid-PRD should not abort the in-flight run.

In-process execution fails all four criteria. The orchestrator needs a different process model.

## Decision

The PRD-to-PR pipeline runs Claude Code as a **subprocess inside a per-PRD git worktree**, with `--output-format=stream-json` so every event (tool call, message, status, error) is a single line on stdout. The orchestrator persists each event live, survives parent-process restarts, and contains crashes inside the subprocess.

### §1 — Per-PRD git worktree, branch-isolated

[`scripts/run-prd.sh`][run-prd] derives a feature slug from the PRD's first H1, creates a worktree at `feat/prd-<slug>`, copies the PRD into it, and invokes the Python runner. The worktree isolates working-directory state — concurrent PRDs cannot stomp each other's files; the operator's interactive session is untouched.

### §2 — Claude Code subprocess via `asyncio.create_subprocess_exec`

[`src/neura/orchestrator/prd_runner.py`][prd-runner] spawns `claude` (the `anthropic-claude-code` Node binary) via `asyncio.create_subprocess_exec`, passing the PRD content on stdin and `--output-format=stream-json` for line-delimited events. The subprocess inherits the worktree as `cwd` so all `Read` / `Edit` / `Write` tool calls land in the per-PRD workspace.

### §3 — Stream-JSON parsing for live event capture

Each stdout line is a JSON event. The runner reads stdout line-by-line via `process.stdout.readline()` and dispatches per event type:

- `assistant` / `user` messages → persisted to the `orchestrator_runs` table.
- `tool_use` / `tool_result` events → persisted with their input/output payloads.
- `result` (terminal) → marks the run complete, captures `session_id`, computes success.
- Unknown event types → logged at WARN; never crash the runner.

The persistence is **live, not batched**. An operator polling the API sees each event within ~100ms of the subprocess emitting it.

### §4 — Graceful shutdown with SIGKILL fallback

When the runner is cancelled (parent process restart, timeout, operator abort) it sends SIGTERM to the subprocess and waits `GRACEFUL_SHUTDOWN_SECONDS = 0.2`. If the subprocess hasn't exited, SIGKILL. The brief grace lets Claude Code flush its terminal `result` event but doesn't block parent-process restart indefinitely.

The persisted event stream survives the kill — operators can pick up the run state from the DB and decide whether to restart.

### §5 — `PRDResult` dataclass for caller integration

```python
@dataclass
class PRDResult:
    session_id: str | None
    success: bool
    # ...other fields elided
```

Callers (the FastAPI route that fires the orchestrator) get a single typed object back. The `session_id` is the Claude Code session UUID, useful for re-attaching with `claude --resume <session>` from the operator's CLI if needed.

### §6 — Worktree cleanup is the operator's job

The runner does not delete the worktree on completion. The branch stays around after the run, including its commits and the PR. Deleting is a manual `git worktree remove` after the PR is merged. This is intentional: failed runs leave forensic evidence; successful runs leave the branch for further hand-edits before final merge.

## Consequences

### Positive

- Crash isolation is real: a segfault, OOM, or runaway loop in the subprocess does not affect Neura's FastAPI process.
- Stream-json gives the operator a live view *and* a durable replay log without separate tracing infrastructure.
- Per-PRD worktree means N concurrent PRDs do not interfere with each other or with interactive editing.
- The pattern composes with [ADR-0002](0002-agent-backend-choice.md) §2 (Claude CLI for streaming sub-agents) — the orchestrator subprocess can itself spawn sub-agents that stream back up.
- `claude --resume <session>` is an escape valve when the orchestrator goes wrong: the operator picks up the session manually.

### Negative

- Subprocess management is intricate: signal handling, stdout backpressure, stderr capture, exit code interpretation. The runner is ~300 lines of careful asyncio.
- A Neura redeploy still terminates in-flight PRDs because the parent (the runner) is hosted in the FastAPI process. True survival-across-restart would require a separate daemon process; we don't have that today.
- Worktree accumulation: failed runs leave worktrees on disk indefinitely. Operators have to clean them up; an unsupervised box can fill up.
- Stream-JSON is an undocumented format — `anthropic-claude-code` patch versions have broken the parser before (commit `60be4aa`). Defensive parsing is required.

### Neutral

- The orchestrator is opinionated about Claude Code being the agent runtime; switching to Codex would require a parallel runner because Codex emits a different stream shape. Worth tracking as the agent surface evolves.

## Alternatives considered

1. **In-process execution via the Claude Agent SDK.** Rejected for the four reasons in Context (long-running, crash isolation, replayable, redeploy survival). The SDK is the right tool for short-lived agent calls; PRDs need a different process model.
2. **External job queue (Celery / Temporal).** Considered. Strong story for restart survival and retry but heavy operational overhead (worker pool, broker, scheduler) for a single workflow type. Defer until we have multiple long-running workflows justifying the platform cost.
3. **Run on Railway as a separate service.** Considered. Solves redeploy survival; doesn't solve crash isolation any better than subprocess; adds a deployment target. Worth revisiting if PRD volume grows beyond one box's CPU/memory.

## Implementation outline

1. `scripts/run-prd.sh` derives slug, creates worktree, validates `claude` and `uv` on PATH, then invokes the Python runner with the PRD path and budget.
2. `src/neura/orchestrator/prd_runner.py` builds the `claude` argv (`claude --print --output-format stream-json --max-turns N --model <m>`), spawns via `asyncio.create_subprocess_exec`, and consumes stdout line-by-line.
3. Each parsed event is persisted to `orchestrator_runs` (one row per run) and `orchestrator_events` (one row per event) inside an open async session.
4. SIGTERM-then-SIGKILL graceful shutdown on cancellation. Worktree is never deleted by the runner.
5. The `/api/orchestrator/runs/:id/events` endpoint streams events to a polling frontend (or `EventSource`).
6. Tests at `tests/orchestrator/test_prd_runner.py` mock the subprocess and exercise event parsing, graceful shutdown, unknown event handling.

## Open questions

- Whether to move the runner to a separate Railway service so Neura redeploys don't abort PRDs. The tradeoff is one more service to deploy/monitor vs ~5% of runs being aborted by routine redeploys.
- Whether to garbage-collect worktrees after the PR merges. Today the operator does it manually; a nightly reaper that checks "branch merged AND no uncommitted changes" could automate it safely.

[run-prd]: ../../scripts/run-prd.sh
[prd-runner]: ../../src/neura/orchestrator/prd_runner.py
