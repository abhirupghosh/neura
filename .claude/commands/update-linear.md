# Update Linear Ticket

Update a Linear ticket's status and add implementation notes.

Arguments format: `<LINEAR-ID> <status> <notes>`
Example: `NEURA-123 done Added webhook validation with retry logic`

Input: $ARGUMENTS

## Steps:

1. Parse $ARGUMENTS to extract:
   - **Ticket ID**: First argument (e.g., NEURA-123)
   - **Status**: Second argument — one of: `todo`, `in-progress`, `in-review`, `done`, `cancelled`
   - **Notes**: Everything after the status

2. Use the Linear MCP tools to:
   a. Fetch the current ticket to confirm it exists
   b. Update the ticket status:
      - `todo` → "Todo" state
      - `in-progress` → "In Progress" state
      - `in-review` → "In Review" state
      - `done` → "Done" state
      - `cancelled` → "Cancelled" state
   c. Add a comment with the implementation notes:
      ```
      ## Status Update
      **Status**: <new-status>
      **Updated by**: Claude Code

      ### Notes
      <notes from arguments>

      ### Git Context
      - **Branch**: <current git branch>
      - **Last commit**: <git log --oneline -1>
      ```

3. If the status is "done":
   - Check if there's an associated PR: `gh pr list --head <current-branch>`
   - If yes, include the PR URL in the comment
   - Add a summary of all commits on this branch:
     ```bash
     git log main..HEAD --oneline
     ```

4. Confirm the update to the user with the ticket URL
