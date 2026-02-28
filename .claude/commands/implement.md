# Implement Feature from Linear Ticket

Implement the feature described in Linear ticket: $ARGUMENTS

## Workflow — follow these steps IN ORDER:

### 1. Fetch & Understand the Ticket
- Use the Linear MCP tools to fetch the full ticket details for $ARGUMENTS
- Read the title, description, acceptance criteria, and any linked tickets
- If the ticket lacks detail, ask the user for clarification before proceeding

### 2. Create Implementation Plan
- Write a detailed implementation plan broken into phases
- Each phase should be a "committable" unit of work
- Post the plan as a comment on the Linear ticket using Linear MCP tools
- Move the ticket status to "In Progress"

### 3. Create Feature Branch
```bash
git checkout -b feat/$ARGUMENTS-<short-kebab-description>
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
   git commit -m "<type>(<scope>): <description> [$ARGUMENTS]"
   ```
7. Update the Linear ticket comment to check off completed steps

### 5. Final Verification
- Run the FULL test suite: `uv run pytest`
- Run lint: `uv run ruff check src tests`
- Run format: `uv run ruff format --check src tests`
- ALL must pass before proceeding

### 6. Push & Create PR
- Push the branch: `git push -u origin HEAD`
- Create PR using:
  ```bash
  gh pr create --title "[$ARGUMENTS] <Feature title>" --body "<PR body>"
  ```
- PR body MUST include:
  - Summary of changes
  - `Resolves $ARGUMENTS` for Linear integration
  - Implementation notes (key decisions, trade-offs)
  - Testing section

### 7. Update Linear Ticket
- Add the PR URL as a comment on the ticket
- Move ticket status to "In Review"
- Add final implementation notes summarizing what was built

### 8. Monitor Greptile Review
- Inform the user that Greptile will review the PR
- Suggest running `/check-pr-loop` to monitor the review
