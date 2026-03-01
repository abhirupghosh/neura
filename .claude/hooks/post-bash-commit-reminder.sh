#!/usr/bin/env bash
# .claude/hooks/post-bash-commit-reminder.sh
# After bash commands, checks if there are uncommitted changes that should be committed as a phase
# Non-blocking — just provides context feedback to Claude

set -euo pipefail

INPUT=$(cat)
COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // empty')

# Skip if this was already a git command
if echo "$COMMAND" | grep -qE '^git (commit|add|stash|push|pull|checkout|branch)'; then
  exit 0
fi

# Skip if not in a git repo
if ! git rev-parse --is-inside-work-tree &> /dev/null 2>&1; then
  exit 0
fi

# Check for uncommitted changes
CHANGED_FILES=$(git diff --name-only 2>/dev/null | wc -l)
STAGED_FILES=$(git diff --cached --name-only 2>/dev/null | wc -l)
UNTRACKED_FILES=$(git ls-files --others --exclude-standard 2>/dev/null | wc -l)
TOTAL=$((CHANGED_FILES + STAGED_FILES + UNTRACKED_FILES))

if [ "$TOTAL" -gt 5 ]; then
  # Get time since last commit
  LAST_COMMIT_TIME=$(git log -1 --format=%ct 2>/dev/null || echo "0")
  NOW=$(date +%s)
  MINUTES_SINCE=$(( (NOW - LAST_COMMIT_TIME) / 60 ))

  if [ "$MINUTES_SINCE" -gt 20 ]; then
    echo "{\"hookSpecificOutput\":{\"hookEventName\":\"PostToolUse\",\"additionalContext\":\"REMINDER: You have $TOTAL uncommitted files and it's been $MINUTES_SINCE minutes since the last commit. Consider committing the current phase with a descriptive message following the format: <type>(<scope>): <description> [LINEAR-ID]\"}}"
    exit 0
  fi
fi

exit 0
