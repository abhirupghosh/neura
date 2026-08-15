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

# Extract a GitHub Issue number from the branch name if present (feat/123-… or
# feat/owner-repo-123-…). Linear NEURA-* is not a ticket id.
if echo "$BRANCH" | grep -qE '(^|/)[0-9]+(-|$)'; then
  TICKET_NUM=$(echo "$BRANCH" | grep -oE '(^|/)[0-9]+' | head -1 | tr -d '/')
  CONTEXT="$CONTEXT\n## Active Ticket\n- **GitHub Issue**: #$TICKET_NUM (this repo unless the branch encodes owner-repo)\n- Comment the issue as you work. Do not file or update Linear NEURA-* tickets.\n"
fi

# GitNexus graph freshness check and context loading
if command -v gitnexus &> /dev/null && [ -d ".gitnexus" ]; then
  GRAPH_AGE=$(find .gitnexus -name "*.db" -mmin +60 2>/dev/null | head -1)
  if [ -n "$GRAPH_AGE" ]; then
    CONTEXT="$CONTEXT\n## GitNexus\n- Graph is stale (>1 hour). Rebuilding in background...\n"
    gitnexus analyze --skip-agents-md > /dev/null 2>&1 &
  else
    CONTEXT="$CONTEXT\n## GitNexus\n- Graph is fresh. MCP tools available: query, context, impact, detect_changes, rename, cypher\n"
  fi

  # Load context for primary changed file on current branch
  CHANGED_FILES=$(git diff --name-only origin/main...HEAD 2>/dev/null || true)
  if [ -n "$CHANGED_FILES" ]; then
    PRIMARY_FILE=$(echo "$CHANGED_FILES" | head -1)
    GN_CONTEXT=$(timeout 2 gitnexus context "$PRIMARY_FILE" 2>/dev/null | jq -r '.symbol.name // empty' 2>/dev/null || true)
    if [ -n "$GN_CONTEXT" ]; then
      CONTEXT="$CONTEXT- Primary changed file context: $PRIMARY_FILE ($GN_CONTEXT)\n"
    fi
  fi
elif command -v gitnexus &> /dev/null; then
  CONTEXT="$CONTEXT\n## GitNexus\n- No index found. Run \`gitnexus analyze\` to build the knowledge graph.\n"
fi

if [ -n "$CONTEXT" ]; then
  echo "{\"hookSpecificOutput\":{\"hookEventName\":\"SessionStart\",\"additionalContext\":\"$CONTEXT\"}}"
fi

exit 0
