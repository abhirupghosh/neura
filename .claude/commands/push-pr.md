# Push Branch and Create PR

Create a pull request for the current branch, referencing Linear tickets: $ARGUMENTS

## Pre-flight Checks (ALL must pass):

1. **Verify branch**: Ensure we're NOT on `main` or `develop`
2. **Check for uncommitted changes**: `git status --porcelain`
   - If there are uncommitted changes, commit them first as a final phase
3. **Run full test suite**: `uv run pytest`
   - If ANY test fails, stop and fix before proceeding
4. **Run lint**: `uv run ruff check src tests`
   - Fix any lint errors before proceeding
5. **Run format check**: `uv run ruff format --check src tests`
   - Fix any formatting issues before proceeding

## Create the PR:

1. Push the branch:
   ```bash
   git push -u origin HEAD
   ```

2. Parse the Linear ticket IDs from $ARGUMENTS (comma-separated, e.g., "NEURA-123, NEURA-124")

3. Generate the PR body with this structure:
   ```
   ## Summary
   <2-3 sentence description of what this PR does>

   ## Linear Tickets
   Resolves <TICKET-1>
   Resolves <TICKET-2>
   (one per line, each prefixed with "Resolves")

   ## Implementation Notes
   <Key architectural decisions, trade-offs, and notable patterns used>

   ## Changes
   <Bulleted list of the major changes, grouped logically>

   ## Testing
   - All existing tests passing
   - New tests added for: <list new test coverage>
   - Coverage: <percentage if available>

   ## Bugs Fixed
   <If any commits in this PR are `fix` type, list each with its journal entry and the reviewer comment that triggered it>
   - BUG-NNN: <summary> — Lesson: <key takeaway>
     - Triggered by: <reviewer name + comment, or "self-discovered">

   ## Checklist
   - [ ] Tests passing
   - [ ] Lint clean
   - [ ] Format clean
   - [ ] Linear tickets updated
   - [ ] Implementation notes added to tickets
   - [ ] Bug fixes logged to Linear + local journal via `/log-bug`
   ```

4. Create the PR:
   ```bash
   gh pr create --title "[<TICKET-IDS>] <Feature title>" --body "<generated body>"
   ```

## Post-PR Steps:

1. For each Linear ticket in $ARGUMENTS:
   - Use Linear MCP tools to move the ticket to "In Review" status
   - Add a comment with the PR URL and final implementation notes
   - Mark any implementation plan checkboxes as complete

2. Inform the user:
   - Share the PR URL
   - Suggest running `/check-pr-loop` to monitor Greptile review
   - Remind them the target is a 4/5 or higher from Greptile
