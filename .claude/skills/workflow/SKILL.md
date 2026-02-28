---
name: neura-dev-workflow
description: "Enforces the Neura development workflow: Linear ticket updates, phased git commits, pre-PR testing, GitHub PR creation with ticket references, and Greptile review monitoring loop."
---

# Neura Development Workflow Skill

## When This Applies
Any time you are writing code, fixing bugs, or implementing features, follow this workflow.

## The Golden Rules

1. **Never commit to main or develop directly**
2. **Every logical unit of work = one commit** (a "phase")
3. **Tests must pass before any PR** (`uv run pytest`)
4. **Lint must be clean before any PR** (`uv run ruff check src tests`)
5. **Linear tickets are always up-to-date**
6. **PRs always reference their Linear tickets**
7. **Greptile must score >= 4/5 before requesting human review**

## Phase Commit Pattern

Think of your work as a series of discrete phases. Each phase should:
- Be independently understandable from its commit message
- Not break the build (tests pass after each phase)
- Be roughly 15-30 minutes of focused work

Examples of good phase boundaries:
- "Add the data model / schema changes"
- "Implement the API endpoint"
- "Add input validation and error handling"
- "Write unit tests for the new endpoint"
- "Add integration tests"
- "Update API documentation"

## Commit Message Format

```
<type>(<scope>): <description> [<LINEAR-ID>]
```

Types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `style`

Examples:
- `feat(webhooks): add payload validation [NEURA-123]`
- `fix(agents): handle timeout in CLI backend [NEURA-456]`
- `test(flows): add PR review edge case coverage [NEURA-789]`

## Branch Naming

- Feature: `feat/<linear-ticket-id>-<short-kebab-description>`
- Bugfix: `fix/<linear-ticket-id>-<short-kebab-description>`
- Example: `feat/NEURA-123-add-webhook-handler`

## Linear Ticket Lifecycle

```
Todo → In Progress → In Review → Done
       ↑                         ↑
       Add impl plan             Add final notes
       as comment                + PR link
```

## Quality Gates (before PR)

```bash
uv run pytest                         # All tests pass
uv run ruff check src tests           # No lint errors
uv run ruff format --check src tests  # Formatting clean
```

## PR Description Template

Every PR body must follow this structure:
- **Summary**: 2-3 sentences on what and why
- **Linear Tickets**: `Resolves NEURA-XXX` per line
- **Implementation Notes**: Architectural decisions and trade-offs
- **Changes**: Grouped list of what changed
- **Testing**: What was tested, coverage numbers

## Bug Journal (Linear + Local)

Every bug fix MUST be documented on Linear and in `.claude/bugs/JOURNAL.md`. This is how agents learn over time.

- **Before starting work**: Read `.claude/bugs/JOURNAL.md` for lessons related to the code you're touching
- **After every `fix` commit**: Run `/log-bug` to log root cause, fix, lesson, and the reviewer comment that triggered it
- **Reviewer attribution**: If a Greptile or human reviewer comment flagged the bug, always quote and attribute it in the log entry
- **Linear integration**: Bug entries are added as comments on the active Linear ticket (or as standalone issues if no ticket exists)
- **Pattern detection**: If 3+ entries share the same root cause pattern, add a `## Recurring Patterns` section to the local journal

## Available Commands

- `/implement <LINEAR-ID>` — Full feature implementation workflow
- `/commit-phase <description>` — Commit current changes as a phase
- `/push-pr <LINEAR-IDs>` — Run tests, create PR, reference tickets
- `/check-pr-loop [PR#]` — Monitor Greptile review (4 cycles x 15 min)
- `/update-linear <LINEAR-ID> <status> <notes>` — Update ticket status
- `/log-bug [summary]` — Log a bug fix to the journal for future agent learning
