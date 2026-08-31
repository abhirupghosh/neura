# Commit Current Phase

Commit the current set of changes as a logical phase of the implementation.

Phase description: $ARGUMENTS

## Steps:

1. Run `git diff --stat` to review what's changed
2. Run `uv run ruff check src tests` to catch lint issues
3. Run `uv run ruff format --check src tests` to verify formatting
4. Run `uv run pytest` to ensure nothing is broken
5. If tests fail, fix the issues first — do NOT commit broken code
6. Stage all changes: `git add -A`
7. Determine the appropriate commit type from the changes:
   - `feat` — new functionality
   - `fix` — bug fix
   - `refactor` — code restructuring without behavior change
   - `test` — adding/updating tests only
   - `docs` — documentation changes only
   - `chore` — tooling, config, dependencies
   - `style` — formatting, whitespace (no logic change)
8. Extract a GitHub Issue ref from the branch name if present
   (`feat/123-…`, `fix/neura-42-…`, or `owner-repo-123`). Format it as
   `owner/repo#N` or `#N` for this repo — that is the only ticket-id form.
9. Commit with message: `<type>(<scope>): $ARGUMENTS`
   Include `[#N]` or `[owner/repo#N]` only when an issue was actually found.
10. Confirm the commit was successful with `git log --oneline -1`

## Bug Journal:
- If the commit type is `fix`, you MUST also log the bug:
  1. Run `/log-bug <summary of what was fixed>`
  2. This comments the linked GitHub Issue (any Neura repo) and updates the local journal
  3. If the fix was prompted by a PR reviewer comment (Greptile or human), include the reviewer's comment URL or text as the trigger
- This is non-optional — every bug fix is a learning opportunity for future agents

## Important:
- If $ARGUMENTS is empty, analyze the diff and generate a descriptive phase name
- Keep commits atomic — one logical change per commit
- If there are unrelated changes, split them into separate commits
