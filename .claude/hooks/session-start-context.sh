#!/usr/bin/env bash
# .claude/hooks/session-start-context.sh
# Loads git status and recent context at session start

set -euo pipefail

CONTEXT=""

# Current branch and status
if git rev-parse --is-inside-work-tree &> /dev/null 2>&1; then
  BRANCH=$(git branch --show-current 2>/dev/null || echo "detached")
  UNCOMMITTED=$(git status --porcelain 2>/dev/null | wc -l)
  LAST_COMMITS=$(git log --oneline -5 2>/dev/null || echo "No commits yet")

  CONTEXT="## Git Context\n- **Current branch**: $BRANCH\n- **Uncommitted files**: $UNCOMMITTED\n- **Recent commits**:\n$LAST_COMMITS\n"

  # Check if there's an open PR for this branch
  if command -v gh &> /dev/null; then
    PR_INFO=$(gh pr view --json number,title,state,url 2>/dev/null || echo "")
    if [ -n "$PR_INFO" ]; then
      PR_NUM=$(echo "$PR_INFO" | jq -r '.number // empty')
      PR_TITLE=$(echo "$PR_INFO" | jq -r '.title // empty')
      PR_STATE=$(echo "$PR_INFO" | jq -r '.state // empty')
      PR_URL=$(echo "$PR_INFO" | jq -r '.url // empty')
      CONTEXT="$CONTEXT\n## Open PR\n- **PR #$PR_NUM**: $PR_TITLE ($PR_STATE)\n- **URL**: $PR_URL\n"
    fi
  fi
fi

# Extract Linear ticket ID from branch name if present
if echo "$BRANCH" | grep -qE '(SAI|ENG|DEV)-[0-9]+'; then
  TICKET_ID=$(echo "$BRANCH" | grep -oE '(SAI|ENG|DEV)-[0-9]+' | head -1)
  CONTEXT="$CONTEXT\n## Active Ticket\n- **Linear ID**: $TICKET_ID\n- Remember to update this ticket's status and implementation notes as you work\n"
fi

if [ -n "$CONTEXT" ]; then
  echo "{\"hookSpecificOutput\":{\"hookEventName\":\"SessionStart\",\"additionalContext\":\"$CONTEXT\"}}"
fi

exit 0
