#!/usr/bin/env bash
# .claude/hooks/post-edit-reindex.sh
# Auto-reindex GitNexus graph after file edits (fire-and-forget)
# Reads tool input from stdin JSON (same mechanism as post-edit-lint.sh)
# Uses flock to prevent concurrent reindex processes from racing

INPUT=$(cat)
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // .tool_input.filePath // empty' 2>/dev/null)

if [ -z "$FILE_PATH" ]; then
  exit 0
fi

# Only reindex for source files
case "${FILE_PATH##*.}" in
  py|ts|tsx|js|jsx)
    # Only run if gitnexus is installed and index exists
    if command -v gitnexus &> /dev/null && [ -d ".gitnexus" ]; then
      LOCK_FILE="/tmp/.gitnexus-reindex.lock"
      (
        flock -n 200 || exit 0  # Skip if another reindex is running
        gitnexus analyze --skip-agents-md >> /tmp/.gitnexus-reindex.log 2>&1 || true
      ) 200>"$LOCK_FILE" &
    fi
    ;;
esac

exit 0
