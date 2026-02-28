# Workflow Configuration Summary — For Claude Code Self-Maintenance

This document describes the complete development workflow configuration installed in this project. Use it to understand, modify, and extend the system.

## Architecture Overview

The system enforces a disciplined dev loop: Linear tickets → phased git commits → pre-PR testing → GitHub PR with ticket refs → Greptile review monitoring → bug journal learning. It's built on 4 layers: CLAUDE.md (rules), hooks (automation), slash commands (workflows), and subagents (delegation).

## File Map

```
CLAUDE.md                                  → Project memory: workflow rules, commit format, subagent delegation table
.mcp.json                                  → MCP servers: Linear (mcp.linear.app) + Greptile (mcp.greptile.com)
.claude/settings.json                      → Hooks + permissions (including MCP tool pre-approval)
.claude/bugs/JOURNAL.md                    → Local bug journal cache (source of truth is Linear)
.claude/hooks/post-edit-lint.sh            → PostToolUse: auto-lint Python after every Edit/Write
.claude/hooks/post-bash-commit-reminder.sh → PostToolUse: nudge to commit after 5+ files / 20+ min
.claude/hooks/session-start-context.sh     → SessionStart: inject git status, open PR, active Linear ticket
.claude/commands/implement.md              → /implement <ID>: full feature lifecycle
.claude/commands/commit-phase.md           → /commit-phase <desc>: lint → test → stage → commit with format
.claude/commands/push-pr.md                → /push-pr <IDs>: test suite → push → PR → update Linear
.claude/commands/check-pr-loop.md          → /check-pr-loop: Greptile monitor (4 cycles × 15 min)
.claude/commands/update-linear.md          → /update-linear <ID> <status> <notes>: ticket status + comment
.claude/commands/log-bug.md                → /log-bug [summary]: log bug fix to Linear + local journal
.claude/commands/run-prd.md                → /run-prd: autonomous PRD-to-PR orchestration instructions
scripts/run-prd.sh                         → Shell entry: worktree creation + delegates to Python runner
src/neura/orchestrator/__init__.py         → Orchestrator package init
src/neura/orchestrator/prd_runner.py       → PRDRunner: Claude subprocess with stream-json tracking
.claude/agents/feature-implementer.md      → Workflow: full-access agent (tools omitted → inherits ALL)
.claude/agents/linear-manager.md           → Workflow: Linear-only agent (explicit MCP tool list)
.claude/agents/greptile-monitor.md         → Workflow: Greptile review agent (MCP wildcard + editing)
.claude/agents/pre-pr-reviewer.md          → Workflow: internal code reviewer (read-only + both MCPs)
.claude/agents/frontend.md                 → Team: Next.js 16, React 19, Tailwind 4, shadcn, SWR, SSE
.claude/agents/backend.md                  → Team: FastAPI, Pydantic, async agents, flows, webhooks, MCP
.claude/agents/database.md                 → Team: MySQL, Alembic, repository pattern, Redis
.claude/agents/frontend-testing.md         → Team: browser tests (agent-browser), React component tests
.claude/agents/e2e-testing.md              → Team: multi-layer integration and E2E tests
.claude/agents/backend-testing.md          → Team: pytest unit tests for src/neura/ (1200+ tests)
.claude/agents/infrastructure.md           → Team: CI/CD, Docker, uv, Alembic ops, env config
.claude/skills/workflow/SKILL.md           → Reusable skill: golden rules, phase commit pattern, PR template
.claude/skills/workflow/CONFIG-SUMMARY.md  → This file: full system reference for self-maintenance
```

## Critical Design Decisions

### 1. Subagent MCP Access (Most Important)

Subagents only get MCP tools if you do ONE of these:
- **Omit `tools:` entirely** → inherits everything from parent (used by `feature-implementer`)
- **Wildcard**: `tools: ..., mcp__greptile__*` → all tools from that server
- **Explicit list**: `tools: ..., mcp__linear__get_issue, mcp__linear__save_issue` → specific tools only

If you add a `tools:` line without MCP entries, the subagent CANNOT access MCP servers. The parent will silently fall back to running those calls itself, polluting its context.

### 2. Permission Mode for Sandboxed Environments

Every subagent MUST use `permissionMode: bypassPermissions` because all instances run in sandboxed environments. This prevents MCP tool calls and bash commands from triggering interactive permission prompts that block automated flows.

The project-level `settings.json` also pre-approves MCP tools:
```json
"allow": [
  "mcp__linear__*",
  "mcp__greptile__*",
  "mcp__claude_ai_Linear__*",
  "mcp__claude_ai_Sentry__*",
  "mcp__plugin_greptile_greptile__*"
]
```

### 3. Hooks

| Hook | Event | Trigger | What It Does |
|---|---|---|---|
| Branch protection | PreToolUse | Edit\|Write on main/develop | Blocks edits, tells agent to create feature branch |
| Auto-lint | PostToolUse | Edit\|Write on .py files | Runs `ruff check`, feeds errors back to agent |
| Commit reminder | PostToolUse | Bash (non-git commands) | Checks file count + time since last commit, nudges |
| Workflow check | Stop | Agent tries to stop | Prompt-based hook checks: commits done? Tests run? PR created? Tickets updated? |
| Context loader | SessionStart | startup | Injects git branch, uncommitted count, open PR, active ticket ID |

### 4. Commit Discipline

Format: `<type>(<scope>): <description> [<LINEAR-ID>]`
Types: feat, fix, refactor, test, docs, chore, style
Rule: One commit per logical phase (~15-30 min of work). Never bundle unrelated changes.

### 5. Quality Gates (before PR)

```bash
uv run pytest                         # All tests pass
uv run ruff check src tests           # No lint errors
uv run ruff format --check src tests  # Formatting clean
```

### 6. PR Protocol

Pre-flight: All quality gates must pass before PR creation.
Body format: Summary → `Resolves NEURA-XXX` per ticket → Implementation Notes → Changes → Bugs Fixed → Testing section.
Post-PR: Greptile monitor runs 4 cycles × 15 min, targets >= 4/5 score.

### 7. Bug Journal (Agent Learning)

Every `fix` commit must be logged via `/log-bug`:
- **Linear**: Bug entry posted as a comment on the active ticket (source of truth)
- **Local**: Entry cached in `.claude/bugs/JOURNAL.md` for fast agent reads
- **Reviewer attribution**: If a Greptile or human comment triggered the fix, it's quoted in the entry
- **Pattern detection**: When 3+ bugs share a root cause, a Recurring Patterns section is added

## Subagent Delegation Table

### Workflow Agents
| Task | Delegate To | Why |
|------|-------------|-----|
| Full feature implementation | `feature-implementer` | Needs all tools + MCP for full lifecycle |
| Linear ticket operations | `linear-manager` | Scoped to Linear MCP + git context |
| Greptile review monitoring | `greptile-monitor` | Scoped to Greptile MCP + file editing |
| Pre-PR code review | `pre-pr-reviewer` | Read-only analysis + both MCPs |
| Bug fix logging | Parent via `/log-bug` | Needs session context |

### Implementation Team Agents
| Task | Delegate To | Owns |
|------|-------------|------|
| React/Next.js components, pages, styling | `frontend` | `frontend/` |
| FastAPI routes, models, agents, flows | `backend` | `src/neura/` (app logic) |
| Schema, migrations, repositories, Redis | `database` | `src/neura/db/`, `memory/`, `redis_keys.py` |
| Browser tests, frontend test infra | `frontend-testing` | `tests/test_browser_*` |
| Multi-layer integration / E2E tests | `e2e-testing` | Integration test files |
| Unit tests for src/neura/ modules | `backend-testing` | `tests/test_*.py` |
| CI/CD, Docker, deployment, env config | `infrastructure` | CI/CD, pyproject.toml |
| Autonomous PRD-to-PR pipeline | `scripts/run-prd.sh` + `prd_runner.py` | Worktree + subprocess + stream-json |

All team agents use `isolation: worktree` (each gets its own git worktree), `permissionMode: bypassPermissions`, and preload the `neura-dev-workflow` skill with domain-specific patterns embedded.

## How to Modify This Configuration

### Adding a new subagent
1. Create `.claude/agents/<name>.md` with YAML frontmatter
2. **MUST include** `permissionMode: bypassPermissions` (sandboxed environment)
3. MCP access — choose one:
   - Omit `tools:` entirely → inherits ALL tools including MCP (use for full-access agents)
   - Add `tools:` with `mcp__<server>__*` wildcards → scoped MCP access
   - Add `tools:` with explicit `mcp__<server>__<tool>` entries → minimal access
4. Add a row to the delegation table in CLAUDE.md
5. Add a row to the delegation table in this file (CONFIG-SUMMARY.md)

### Adding a new slash command
1. Create `.claude/commands/<name>.md`
2. Use `$ARGUMENTS` placeholder for user input
3. Reference quality gates: `uv run pytest`, `uv run ruff check src tests`, `uv run ruff format --check src tests`
4. Add to the "Slash Commands" table in CLAUDE.md
5. Add to the "Available Commands" list in `.claude/skills/workflow/SKILL.md`

### Adding a new hook
1. Create `.claude/hooks/<name>.sh`, make executable (`chmod +x`)
2. Add the hook config to `.claude/settings.json` under the appropriate event
3. Use `$CLAUDE_PROJECT_DIR` for path references in the command
4. Input arrives as JSON on stdin, parse with `jq`
5. Output JSON to stdout: `{"decision": "block", "reason": "..."}` to block, or exit 0 to allow
6. Add a row to the "Active Hooks" table in CLAUDE.md

### Adding a new MCP server
1. Add to `.mcp.json` in project root
2. Add `mcp__<server-name>__*` to `permissions.allow` in `.claude/settings.json`
3. Update any subagents that need access (add to their `tools:` list or verify they inherit via omission)
4. Update the MCP Servers table in CLAUDE.md
5. Update this file's File Map section

### Changing test/lint/format commands
Update ALL of these locations (they must stay in sync):
1. `CLAUDE.md` → "Quick Reference" and "Quality Gates" sections
2. `.claude/hooks/post-edit-lint.sh` → lint commands per file extension
3. `.claude/commands/commit-phase.md` → step 2-3 (lint + format check)
4. `.claude/commands/push-pr.md` → pre-flight check commands
5. `.claude/commands/implement.md` → phase verification commands (steps 3-5)
6. `.claude/skills/workflow/SKILL.md` → "Quality Gates" section

### Tuning commit reminder thresholds
Edit `.claude/hooks/post-bash-commit-reminder.sh`:
- `TOTAL -gt 5` → file count threshold
- `MINUTES_SINCE -gt 20` → time threshold in minutes

### Tuning Greptile loop
Edit `.claude/commands/check-pr-loop.md`:
- `sleep 900` → interval between checks (seconds)
- "up to 4 iterations" → max cycle count
- "4/5" → minimum passing score
