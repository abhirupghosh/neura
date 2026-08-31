# Update a GitHub Issue

Update a GitHub Issue and add implementation notes.

Arguments format: `<ISSUE-REF> <status> <notes>`
Example: `abhirupghosh/neura#338 in-progress Added webhook validation`

`$ISSUE-REF` is `owner/repo#number` or `#number` (current repo) — that is the
only valid ticket-id form.

Input: $ARGUMENTS

## Steps:

1. Parse $ARGUMENTS to extract:
   - **Issue ref**: First argument (`owner/repo#N` or `#N`)
   - **Status**: Second argument — one of: `todo`, `in-progress`, `in-review`, `done`, `cancelled`
   - **Notes**: Everything after the status

2. Expand `#N` to `owner/repo#N` via `gh repo view --json nameWithOwner`.

3. Use `gh issue`:
   a. `gh issue view owner/repo#N` to confirm it exists
   b. Comment:
      ```
      ## Status Update
      **Status**: <new-status>
      **Updated by**: agent

      ### Notes
      <notes from arguments>

      ### Git Context
      - **Branch**: <current git branch>
      - **Last commit**: <git log --oneline -1>
      ```
   c. Status mapping (GitHub Issues are open or closed, so the comment carries the detail):
      - `todo` / `in-progress` / `in-review` → leave the issue open; comment is the record
      - `done` → `gh issue close owner/repo#N --reason completed` after commenting
      - `cancelled` → `gh issue close owner/repo#N --reason not planned` after commenting

4. If the status is "done":
   - Check if there's an associated PR: `gh pr list --head <current-branch>`
   - If yes, include the PR URL in the comment
   - Add a summary of all commits on this branch:
     ```bash
     git log main..HEAD --oneline
     ```

5. Confirm the update to the user with the issue URL
