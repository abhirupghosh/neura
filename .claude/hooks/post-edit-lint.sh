#!/usr/bin/env bash
# .claude/hooks/post-edit-lint.sh
# Runs ruff lint on edited Python files after every edit/write operation
# Returns feedback to Claude if there are lint issues

set -euo pipefail

INPUT=$(cat)
TOOL_NAME=$(echo "$INPUT" | jq -r '.tool_name // empty')
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // .tool_input.filePath // empty')

if [ -z "$FILE_PATH" ]; then
  exit 0
fi

# Get file extension
EXT="${FILE_PATH##*.}"

# Only lint Python files
case "$EXT" in
  py)
    if command -v ruff &> /dev/null; then
      LINT_OUTPUT=$(ruff check "$FILE_PATH" 2>&1 || true)
      if [ -n "$LINT_OUTPUT" ]; then
        echo "{\"decision\": \"block\", \"reason\": \"Lint errors in $FILE_PATH:\\n$LINT_OUTPUT\"}"
        exit 0
      fi
    elif command -v uv &> /dev/null; then
      LINT_OUTPUT=$(uv run ruff check "$FILE_PATH" 2>&1 || true)
      if [ -n "$LINT_OUTPUT" ]; then
        echo "{\"decision\": \"block\", \"reason\": \"Lint errors in $FILE_PATH:\\n$LINT_OUTPUT\"}"
        exit 0
      fi
    fi
    ;;
esac

exit 0
