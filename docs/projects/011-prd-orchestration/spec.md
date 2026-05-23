---
doc_id: projects.011-prd-orchestration
title: 011. PRD-to-PR Orchestrator (Autonomous Pipeline)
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
human_summary: PRD-to-PR autonomous orchestrator. Takes a PRD markdown file, creates a git worktree + feature branch, spawns Claude Code with --output-format stream-json, tracks the session live, creates a Linear board with one ticket per phase, implements + commits + opens a PR, then monitors Greptile until score >= 4/5. Exposed as the /run-prd slash command and the scripts/run-prd.sh CLI entry point. Generalizes the per-19-issue swarm coordination of project 006 into a reusable PRD-driven pipeline.
machine_summary: "PRD-orchestration project spec. scripts/run-prd.sh validates prerequisites (claude CLI in PATH, PRD file exists), creates a git worktree + feature branch, copies the PRD into it, and delegates to src/neura/orchestrator/prd_runner.py. The Python runner spawns Claude Code via subprocess with --output-format stream-json + --permission-mode bypassPermissions, parses stream-json events into typed AgentStatus transitions (INITIALIZING / RUNNING / WAITING / COMPLETED / FAILED), enforces a graceful 5-step shutdown with GRACEFUL_SHUTDOWN_SECONDS = 0.2 between signals, surfaces session state via PRDResult, and honors the --max-budget USD cap. Pairs with project 006 (swarm coordination — generalizes that approach) and ADR-0011 (subprocess pipeline)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- orchestrator
- agents
- prd-pipeline
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0011-prd-to-pr-orchestrator-subprocess
  - decisions.0002-agent-backend-choice
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.006-orchestrator
  - projects.007-streaming
  - architecture.flow-runner
disclosure_group: overview
source_paths:
  md: docs/projects/011-prd-orchestration/spec.md
  html: docs/projects/011-prd-orchestration/spec.html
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
  author: docs-overhaul-project-author
  change_type: updated
  summary: Filled spec from scripts/run-prd.sh, src/neura/orchestrator/prd_runner.py, and the /run-prd slash command.
  content_changed: true
  reviewers: []
  related_pr: null
order: 11
summary: PRD-to-PR autonomous orchestrator — worktree subprocess pipeline + stream-json tracking + Linear board + Greptile review loop.
---

# 011. PRD-to-PR Orchestrator (Autonomous Pipeline)

> **Companion HTML:** [spec.html](spec.html)
> **Generalizes:** [006-orchestrator/spec.md](../006-orchestrator/spec.md) — the 19-issue CLI Agent Orchestrator swarm. This project extracts the reusable parts (worktree, branch, subprocess, stream tracking) into a PRD-driven pipeline.

## Problem

Project 006 (Agent-Swarm Orchestrator) coordinated 19 Linear issues across 5 waves and 6 agents for one specific buildout (the CLI Agent Orchestrator itself). Every time a new initiative needed similar coordination — "implement this PRD, file Linear tickets, open PRs, watch Greptile" — we would have to hand-instantiate a swarm. Three pain points:

1. **No PRD-driven entry point.** A human-written PRD (`PRD-feature-X.md`) is the natural input for "do this initiative," but Neura had no CLI or slash command that took a PRD and ran it through to PR.
2. **No reusable subprocess + stream tracking.** Project 007's `ProcessManager` is general-purpose, but its usage in the swarm was hand-wired. A second instance (a different initiative) had no canonical script to copy from.
3. **No Greptile review loop integration.** The `/check-pr-loop` slash command exists but is invoked manually. An autonomous pipeline should run it as part of the close-out.

The `/run-prd` slash command (per the CLAUDE.md slash-commands table) wraps the autonomous PRD-to-PR flow: parse PRD → create Linear board → implement in worktree → PR → monitor Greptile review. The `scripts/run-prd.sh` shell entry point is the corresponding CLI surface.

Per [ADR-0011](../../decisions/0011-prd-to-pr-orchestrator-subprocess.md), the pipeline is implemented as a **subprocess** (not in-process) so it can survive the parent shell, run with `--permission-mode bypassPermissions` inside an isolated worktree, and be killed independently.

## Goal

Ship the autonomous PRD-to-PR pipeline such that running `./scripts/run-prd.sh <prd.md>` (or invoking the `/run-prd` slash command in a Claude Code session) creates a git worktree + feature branch, copies the PRD into it, spawns Claude Code with `--output-format stream-json`, tracks the session live via typed `AgentStatus` transitions, enforces a graceful 5-step shutdown on signal, honors a `--max-budget USD` cap, surfaces the result via a `PRDResult` dataclass, and — when integrated with the Linear + Greptile MCP layer — files Linear tickets per phase, opens a PR, and monitors Greptile review through `/check-pr-loop`.

## Non-goals

- **Multi-agent swarm execution.** The PRD orchestrator runs one Claude Code session against the PRD; multi-agent swarms (like project 006) are a separate pattern that this generalization does NOT replace. The PRD pipeline targets initiatives that fit one capable agent.
- **PRD parsing into a structured plan.** The PRD is passed verbatim to Claude Code; the agent itself decides how to break it down. We do not build a PRD AST or template engine.
- **Cross-machine session migration.** Same constraint as project 007 — a session is bound to its host.
- **A web UI for monitoring.** The session is observable via PM2 logs + Slack updates + Linear ticket comments. No new UI surface here.
- **Budget enforcement beyond a hard cap.** `--max-budget USD` is a hard cap, not a dynamic warning threshold.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| CLI entry | `scripts/run-prd.sh` — validates PRD file exists + `claude` CLI in PATH, parses `--model` and `--max-budget` flags, creates worktree + feature branch, delegates to Python runner | `scripts/run-prd.sh` |
| Python runner | `prd_runner.py` — spawns Claude Code via `subprocess`, parses stream-json events, enforces graceful shutdown, surfaces `PRDResult` | `src/neura/orchestrator/prd_runner.py` |
| Result dataclass | `PRDResult(session_id, success, ...)` | `src/neura/orchestrator/prd_runner.py` |
| Graceful shutdown | `GRACEFUL_SHUTDOWN_SECONDS = 0.2` between signal steps; signal handler in the Python runner | `src/neura/orchestrator/prd_runner.py` |
| Stream-json parsing | Typed `AgentStatus` transitions consumed from the Claude Code stdout stream (`--output-format stream-json`) | `src/neura/orchestrator/prd_runner.py`, `src/neura/agents/base.py` (status enum) |
| Permission mode | `--permission-mode bypassPermissions` for autonomous operation inside the isolated worktree | `prd_runner.py` |
| Slash command | `/run-prd <prd-file>` CLAUDE.md slash command wraps the CLI entry | `.claude/commands/run-prd.md` |
| Linear integration | Per-phase ticket creation via Linear MCP from inside the Claude Code session (the agent calls Linear MCP tools as it works) | Linear MCP (`mcp_servers/linear.yaml`) |
| Greptile loop | Close-out invokes `/check-pr-loop` slash command, which polls Greptile review 4x at 15-minute intervals and auto-fixes addressable comments | `.claude/commands/check-pr-loop.md` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Reversibility | Worktree + feature branch isolate the run from `main`. If the PRD run produces a failed PR, the worktree is removed and the branch is abandoned (or `gh pr close --delete-branch`). |
| Process boundary | Subprocess (not in-process) per [ADR-0011](../../decisions/0011-prd-to-pr-orchestrator-subprocess.md) — the runner can be killed independently; the parent shell can exit without orphaning the agent. |
| Trust boundary | `--permission-mode bypassPermissions` is acceptable because the worktree is sandboxed; the agent only sees the working copy + the PRD file. CLI processes do not see Neura's session bearers; only forwarded `ANTHROPIC_API_KEY`. |
| Idempotency | Re-running `./scripts/run-prd.sh <same-prd>` creates a fresh worktree + branch; the agent decides whether to no-op or re-do. No global state mutation outside the worktree. |
| Observability | Stream-json events parsed into typed `AgentStatus` transitions; `PRDResult` carries `session_id` for trace correlation. Langfuse integration (project 005 / 009) traces every LLM call inside the Claude Code session. |
| Reversibility (signal) | Graceful 5-step shutdown with `GRACEFUL_SHUTDOWN_SECONDS = 0.2` between steps (mirrors project 007's ProcessManager kill sequence at a tighter cadence appropriate for one-shot PRD runs). |
| ADR cited | Per [ADR-0011](../../decisions/0011-prd-to-pr-orchestrator-subprocess.md), subprocess (not in-process); per [ADR-0002](../../decisions/0002-agent-backend-choice.md), Claude Code is the chosen autonomous backend. |

## Pipeline shape

```
human writes PRD ────► ./scripts/run-prd.sh prd.md  OR  /run-prd prd.md
                                  │
                                  ▼
                      validate (claude in PATH, PRD exists)
                                  │
                                  ▼
                      create git worktree + branch
                      copy PRD into worktree
                                  │
                                  ▼
                      spawn Claude Code
                       --output-format stream-json
                       --permission-mode bypassPermissions
                       --max-budget USD  (optional)
                                  │
                                  ▼
                      prd_runner.py parses stream-json
                      emits AgentStatus transitions
                                  │
                       ┌──────────┼──────────┐
                       │          │          │
                       ▼          ▼          ▼
                  Linear MCP   git ops   Langfuse traces
                  (create      (commit,  (LLM call
                   tickets)    push)      tracing)
                                  │
                                  ▼
                       gh pr create
                                  │
                                  ▼
                       /check-pr-loop (Greptile, 4x @ 15min)
                                  │
                                  ▼
                       PRDResult(session_id, success, ...)
```

## Tests / verification

| Gate | How |
|---|---|
| Shell validation | `./scripts/run-prd.sh` rejects missing PRD with non-zero exit; rejects missing `claude` CLI with non-zero exit. |
| Worktree isolation | The PRD copy lands inside the new worktree directory; the parent repo is unaffected. |
| Subprocess lifecycle | `prd_runner.py` spawns Claude Code, parses stream-json into `AgentStatus`, exits cleanly on SIGTERM via the graceful 5-step sequence. |
| Budget cap | When `--max-budget` is specified and exceeded mid-run, the runner sends SIGTERM and reports `success=False` with reason `budget_exceeded`. |
| Slash command wiring | `/run-prd <prd.md>` invocation runs the same path as the shell entry. |
| Greptile loop integration | After PR creation, the Greptile loop polls 4x at 15-minute intervals; failures bubble into the run log. |

## Exit criteria

- [x] `scripts/run-prd.sh` exists with PRD + claude CLI validation.
- [x] `src/neura/orchestrator/prd_runner.py` implements the subprocess + stream-json parser + `PRDResult`.
- [x] Graceful shutdown enforced with `GRACEFUL_SHUTDOWN_SECONDS` between signal steps.
- [x] `--model` and `--max-budget` flags surface to the runner.
- [x] `--permission-mode bypassPermissions` passed to Claude Code.
- [x] `/run-prd` slash command wraps the CLI entry.
- [x] Linear MCP tools available to the spawned Claude Code session.
- [ ] Greptile review loop (`/check-pr-loop`) auto-invoked at PR-creation close-out (currently a manual step).
- [ ] End-to-end PRD-to-merged-PR demo on a real PRD without human intervention.
- [ ] Budget-cap enforcement tested with a real Claude Code session.

## Open questions

1. **PRD phase tracking** — currently the agent decides how to break a PRD into phases. Should we enforce a "one Linear ticket per H2 heading" rule? Tracked.
2. **Long-running PRDs (>1 hour)** — the subprocess survives the parent shell but PM2 / systemd supervision is not configured. For multi-hour PRDs we need durable supervision.
3. **Worktree cleanup on failure** — currently failed runs leave the worktree behind for forensics. We need a `--cleanup-on-failure` flag or a periodic sweeper.
4. **Multi-agent PRDs** — when a PRD genuinely needs multi-agent coordination (à la project 006), how does the runner detect this and escalate to a swarm? Open question.
5. **Greptile auto-invocation** — currently a manual `/check-pr-loop` call after the PR is created. Auto-invoking it at close-out is the natural finishing touch but introduces a long tail (4 × 15min = 60 minutes). Tracked.

## References

- ADR: [decisions/0011-prd-to-pr-orchestrator-subprocess.md](../../decisions/0011-prd-to-pr-orchestrator-subprocess.md) — subprocess (not in-process) decision.
- ADR: [decisions/0002-agent-backend-choice.md](../../decisions/0002-agent-backend-choice.md) — Claude Code is the autonomous backend.
- Companion project: [006-orchestrator/spec.md](../006-orchestrator/spec.md) — 19-issue swarm coordination (the specific instance this generalizes).
- Related project: [007-streaming/spec.md](../007-streaming/spec.md) — per-issue technical spec for the 19-issue CLI Agent Orchestrator.
- Architecture: [architecture/flow-runner.md](../../architecture/flow-runner.md) — how flows integrate with the agent runner.
- Source: `scripts/run-prd.sh`, `src/neura/orchestrator/prd_runner.py`.
- Slash commands: `/run-prd <prd-file>`, `/check-pr-loop`.
