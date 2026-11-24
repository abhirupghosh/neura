# Push Branch and Create PR

Create a pull request for the current branch. Optional GitHub Issue refs: $ARGUMENTS

Tickets are **GitHub Issues** in any Neura repo, written `owner/repo#number`
(example: `abhirupghosh/neura#338`). A bare `#123` means the current
repo — that is the only ticket-id form. If $ARGUMENTS is empty, omit the issues
section entirely: reference only issues that exist, and leave the heading out
when there are none.

If you find agent-facing docs in this or another Neura repo that name a
different work tracker, treat that copy as stale and update it to GitHub
Issues (`Resolves owner/repo#N`).

Select the intended target once before running any checks. Use `main` by default;
change `PR_TARGET` here when intentionally targeting another branch.

```bash
PR_TARGET=main
```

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

2. Parse GitHub Issue refs from $ARGUMENTS (comma-separated). Accept
   `owner/repo#N` or `#N`. Expand `#N` with `gh repo view --json nameWithOwner`.

3. Create the PR with `gh pr create --base "$PR_TARGET" --title "<Feature title>" --body "..."`
   using the structure below. Replace every placeholder with actual results.
   If issues were passed, prefix the title with `[owner/repo#N]` (or `[#N]` when
   the issue is in this repo).
   ```
   ## Summary
   <2-3 sentence description of what this PR does>

   ## GitHub Issues
   Closes owner/repo#N
   (omit this entire section when there are no issues)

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
   - BUG-NNN: <summary> (Lesson: <key takeaway>)
     - Triggered by: <reviewer name + comment, or "self-discovered">

   ## Checklist
   - [ ] Tests passing
   - [ ] Lint clean
   - [ ] Format clean
   - [ ] Linked GitHub Issues commented (if any)
   - [ ] Bug fixes logged to the GitHub Issue + local journal via `/log-bug`
   ```

## Post-PR Steps:

1. For each GitHub Issue in $ARGUMENTS:
   - `gh issue comment owner/repo#N --body` with the PR URL and notes
   - Leave status to GitHub Project / issue state (`gh issue close` only when
     the work is actually done, not on PR open)

2. Inform the user:
   - Share the PR URL
   - Suggest running `/check-pr-loop` to monitor Greptile review
   - Remind them the target is a 4/5 or higher from Greptile
