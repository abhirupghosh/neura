# Autonomous PRD-to-PR Pipeline

You are the PRD orchestrator. Your job is to take a PRD (Product Requirements Document) and autonomously implement it end-to-end: parse requirements, create Linear tickets, implement code, run quality gates, create a PR, and monitor review — all without stopping.

## Input

The PRD is at `prompted_plan.md` in the current working directory. Read it now.

## Phase 1: Parse PRD

1. Read `prompted_plan.md` thoroughly
2. Extract: feature name, requirements, acceptance criteria, technical constraints
3. Classify each work item by agent type:
   - `agent:backend` — FastAPI, models, agents, flows, webhooks, MCP, tools
   - `agent:frontend` — React/Next.js components, pages, styling
   - `agent:database` — Schema, migrations, repositories, Redis
   - `agent:infrastructure` — CI/CD, Docker, env config
   - `agent:testing` — Tests (unit, integration, E2E, browser)
4. Determine dependency order: database → backend → frontend → testing (infra can be parallel)
5. Print a summary of all work items with their agent types and dependencies

## Phase 2: Create Linear Board

Use Linear MCP tools to create a project with typed, blocked tickets:

1. `list_teams` → get the team ID
2. `list_issue_labels` → check for existing agent-type labels (`agent:backend`, `agent:frontend`, `agent:database`, `agent:infrastructure`, `agent:testing`). Create missing ones with `create_issue_label`.
3. `save_project` → create project titled "PRD: <feature-name>"
4. For each work item:
   - `save_issue` with: title, description (from PRD), agent-type label, priority (based on dependency depth), project reference
   - Include acceptance criteria in the ticket description
5. For dependencies:
   - `save_issue` to add `blockedBy` relationships between tickets
6. `create_comment` on each ticket with the implementation plan extracted from the PRD

Print the created project URL and all ticket IDs.

## Phase 3: Implement Tickets (Dependency Order)

Process tickets starting from unblocked ones (deepest dependencies first):

For each ticket:

1. **Claim**: Move to "In Progress" via `save_issue`
2. **Context**: Read `.claude/bugs/JOURNAL.md` for lessons relevant to the code you're about to touch
3. **Implement**: Write the code + tests following the patterns from the matching agent definition:
   - Backend: async-first, Pydantic models, `from __future__ import annotations`, structlog
   - Frontend: Next.js 16, React 19, Tailwind 4, shadcn components
   - Database: SQLAlchemy, Alembic migrations, repository pattern
   - Infrastructure: GitHub Actions, uv, Docker
4. **Quality gates** (must pass before moving on):
   ```bash
   uv run ruff check src tests
   uv run ruff format --check src tests
   uv run pytest
   ```
5. **Commit**: `<type>(<scope>): <description> [<LINEAR-ID>]`
   - One commit per logical unit of work
   - Never bundle unrelated changes
6. **Bug fixes**: If you fix a bug during implementation, log it:
   - Add entry to `.claude/bugs/JOURNAL.md` with root cause, fix, and lesson learned
7. **Update ticket**: `create_comment` on the Linear ticket with progress notes
8. **Complete**: Move ticket to "Done" via `save_issue`

## Phase 4: Create PR

Follow the `/push-pr` pattern:

1. **Pre-flight checks** (all must pass):
   ```bash
   uv run pytest
   uv run ruff check src tests
   uv run ruff format --check src tests
   git status  # no uncommitted changes
   ```
2. **Push**: `git push -u origin HEAD`
3. **Create PR** using `gh pr create`:
   - Title: concise summary of the PRD feature (under 70 chars)
   - Body format:
     ```
     ## Summary
     <2-3 sentences describing the feature>

     ## Linear Tickets
     - Resolves NEURA-XXX: <ticket title>
     - Resolves SAI-YYY: <ticket title>
     ...

     ## Changes
     <bulleted list of key changes by area>

     ## Testing
     <what tests were added/modified>
     ```
4. **Update all tickets** to "In Review" status

## Phase 5: Review Loop

Monitor for review feedback (up to 4 cycles, 15 min apart):

1. Check for Greptile review via MCP tools or `gh pr view`
2. If review score >= 4/5 and no critical comments → proceed to Phase 6
3. If actionable comments exist:
   - Fix each issue
   - Run quality gates again
   - Commit with `fix(<scope>): address review - <summary> [<LINEAR-ID>]`
   - Push
   - Log any bugs found via the journal
4. Wait 15 minutes, then re-check (up to 4 total cycles)
5. If still not passing after 4 cycles, post a summary comment on the PR requesting human review

## Phase 6: Finalize

1. Update all Linear tickets to "Done"
2. Post a final summary comment on the Linear project with:
   - Total tickets completed
   - PR link
   - Bugs found and fixed
   - Review score
3. Print final status to stdout

## Rules

- **Never stop mid-implementation** — if something fails, diagnose and fix it
- **Never skip quality gates** — lint, format, and tests must pass before every commit
- **One commit per logical phase** — keep commits atomic and meaningful
- **Always update Linear** — tickets must reflect current status at all times
- **Log all bugs** — every fix gets a journal entry with root cause and lesson
- **Follow existing patterns** — read agent definitions and existing code before writing new code
