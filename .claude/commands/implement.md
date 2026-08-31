# Implement Feature from a GitHub Issue

Implement the feature described in GitHub Issue: $ARGUMENTS

`$ARGUMENTS` is `owner/repo#number` (any Neura repo) or `#number` for this
repo. Work tracking lives in GitHub Issues, so that is the only ticket-id form.

If agent-facing docs name any other work tracker, that copy is stale — update it
to GitHub Issues before or with this work.

## Workflow — follow these steps IN ORDER:

### 1. Fetch & Understand the Issue
- `gh issue view owner/repo#N` for title, body, labels, and comments
- If the issue lacks detail, ask the user for clarification before proceeding

### 2. Create Implementation Plan
- Write a detailed implementation plan broken into phases
- Each phase should be a "committable" unit of work
- Comment the plan on the GitHub Issue: `gh issue comment owner/repo#N --body …`
- Record status on the issue itself; the comment is the status record

### 3. Create Feature Branch
```bash
git checkout -b feat/<number>-<short-kebab-description>
```

### 4. Implement Phase by Phase
For EACH phase in your plan:
1. Implement the code changes for this phase
2. Write or update tests for the changes
3. Run lint: `uv run ruff check src tests`
4. Run format check: `uv run ruff format --check src tests`
5. Run tests: `uv run pytest`
6. Stage and commit:
   ```bash
   git add -A
   git commit -m "<type>(<scope>): <description> [#<number>]"
   ```
7. Comment the GitHub Issue to check off completed steps

### 5. Final Verification
- Run the FULL test suite: `uv run pytest`
- Run lint: `uv run ruff check src tests`
- Run format: `uv run ruff format --check src tests`
- ALL must pass before proceeding

### 6. Push & Create PR
- Push the branch: `git push -u origin HEAD`
- Create PR using `/push-pr owner/repo#N` (or `#N` for this repo)
- PR body MUST include:
  - Summary of changes
  - `Closes owner/repo#N` (or `Closes #N` when same repo)
  - Implementation notes (key decisions, trade-offs)
  - Testing section

### 7. Update the GitHub Issue
- Comment the PR URL on the issue
- Add final implementation notes summarizing what was built

### 8. Monitor Greptile Review
- Inform the user that Greptile will review the PR
- Suggest running `/check-pr-loop` to monitor the review
