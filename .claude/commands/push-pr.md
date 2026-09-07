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
change `PR_TARGET` here when intentionally targeting another branch. Keep these
variables for every command below.

```bash
PR_TARGET=main
PR_BASE_REF="origin/$PR_TARGET"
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

6. **PR Lens**: Follow `.github/PR_LENS.md`. Author `.pr-lens/graph.json` from
   the committed diff against `$PR_BASE_REF`, run
   `bash scripts/pr-lens-pre-pr.sh "$PR_BASE_REF"`, and inspect the SVGs. Record the
   base/head SHAs. Fix validation errors before creating the PR. Attach through
   `gh --attach` when supported or the documented private evidence fallback.
   If attachment needs a PR number, create a draft and attach before marking ready.

## Create the PR:

1. Push the branch:
   ```bash
   git push -u origin HEAD
   ```

2. Parse GitHub Issue refs from $ARGUMENTS (comma-separated). Accept
   `owner/repo#N` or `#N`. Expand `#N` with `gh repo view --json nameWithOwner`.

3. Create `.pr-lens/` if needed and **write the completed PR body to
   `.pr-lens/body.md`** with the structure below. Replace every placeholder with
   actual results. For direct attachment, put a Markdown image in the PR Lens
   section referencing the actual dark architecture SVG from
   `.pr-lens/rendered/manifest.json`: `![What this diagram shows](<actual SVG path>)`.
   The image path must be the same file passed to `--attach` in step 4.
   ```
   ## Summary
   <2-3 sentence description of what this PR does>

   ## PR Lens
   <Architecture diagram or durable private evidence link; base/head SHAs and validation result>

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
   - BUG-NNN: <summary> — Lesson: <key takeaway>
     - Triggered by: <reviewer name + comment, or "self-discovered">

   ## Checklist
   - [ ] PR Lens validated and visually inspected for the final base/head
   - [ ] Diagram attached and accessible to reviewers
   - [ ] Tests passing
   - [ ] Lint clean
   - [ ] Format clean
   - [ ] Linked GitHub Issues commented (if any)
   - [ ] Bug fixes logged to the GitHub Issue + local journal via `/log-bug`
   ```

4. Check `gh pr create --help` for `--attach`. On a supporting version, select
   the rendered dark architecture view and create the PR with that attachment:
   ```bash
   PR_LENS_SVG=$(node -e '
     const fs = require("node:fs");
     const manifest = JSON.parse(fs.readFileSync(".pr-lens/rendered/manifest.json", "utf8"));
     const asset = manifest.assets.find(a => a.lens === "architecture" && a.theme === "dark");
     if (!asset) throw new Error("Render an architecture diagram before creating the PR");
     console.log(".pr-lens/rendered/" + asset.path);
   ') || exit 1
   gh pr create --base "$PR_TARGET" --title "<Feature title>" \
     --body-file .pr-lens/body.md --attach "$PR_LENS_SVG"
   ```
   If issues were passed, prefix the title with `[owner/repo#N]` (or `[#N]` when
   the issue is in this repo).

   On an older GitHub CLI, replace the local image reference in the body file
   with an explicit evidence-pending note, then create a **draft** using
   `gh pr create --draft --base "$PR_TARGET" --title "<Feature title>" --body-file .pr-lens/body.md`.
   Complete the private evidence upload described in `.github/PR_LENS.md`, replace
   that note with its durable link, and edit the PR body before marking it ready.
   Read back the published body with `gh pr view --json body` and verify the image
   points to an uploaded asset, not `.pr-lens/`; repair the reference if necessary.

## Post-PR Steps:

1. For each GitHub Issue in $ARGUMENTS:
   - `gh issue comment owner/repo#N --body` with the PR URL and notes
   - Leave status to GitHub Project / issue state (`gh issue close` only when
     the work is actually done, not on PR open)

2. Inform the user:
   - Share the PR URL
   - Suggest running `/check-pr-loop` to monitor Greptile review
   - Remind them the target is a 4/5 or higher from Greptile
