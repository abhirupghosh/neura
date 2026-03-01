#!/usr/bin/env bash
set -euo pipefail

# ---------------------------------------------------------------
# run-prd.sh — Autonomous PRD-to-PR pipeline entry point
#
# Usage: ./scripts/run-prd.sh <path-to-prd.md> [--model MODEL] [--max-budget USD]
#
# Creates a git worktree + feature branch, copies the PRD into it,
# and delegates to the Python runner which spawns Claude Code with
# --output-format stream-json for live session tracking.
# ---------------------------------------------------------------

usage() {
  echo "Usage: $0 <prd-file> [--model MODEL] [--max-budget USD]"
  echo ""
  echo "Options:"
  echo "  --model MODEL       Claude model to use (e.g. sonnet, opus)"
  echo "  --max-budget USD    Maximum budget in USD"
  exit 1
}

[[ $# -lt 1 ]] && usage

PRD_PATH="$1"
shift

# --- Validate prerequisites ---
[[ -f "$PRD_PATH" ]] || { echo "Error: PRD file not found: $PRD_PATH"; exit 1; }
command -v claude >/dev/null 2>&1 || { echo "Error: claude CLI not found in PATH"; exit 1; }
command -v uv >/dev/null 2>&1 || { echo "Error: uv not found in PATH"; exit 1; }

# --- Derive feature slug from first H1 heading or filename ---
FEATURE_SLUG=$(grep -m1 '^# ' "$PRD_PATH" | sed 's/^# //' \
  | tr '[:upper:]' '[:lower:]' | tr ' ' '-' | tr -cd 'a-z0-9-' | head -c 40)
[[ -z "$FEATURE_SLUG" ]] && FEATURE_SLUG=$(basename "$PRD_PATH" .md | tr ' ' '-' | tr -cd 'a-z0-9-' | head -c 40)

# --- Resolve repo root ---
REPO_ROOT=$(git rev-parse --show-toplevel)
BRANCH="feat/prd-${FEATURE_SLUG}"
WORKTREE_PATH="${REPO_ROOT}/.claude/worktrees/prd-${FEATURE_SLUG}"

# --- Create branch + worktree ---
if git worktree list --porcelain | grep -q "branch refs/heads/${BRANCH}"; then
  echo "Worktree for branch ${BRANCH} already exists, reusing..."
  git worktree add "$WORKTREE_PATH" "$BRANCH" 2>/dev/null || true
else
  git worktree add -b "$BRANCH" "$WORKTREE_PATH" HEAD 2>/dev/null || \
    git worktree add "$WORKTREE_PATH" "$BRANCH" 2>/dev/null || true
fi

# --- Copy PRD into worktree ---
PRD_ABS=$(cd "$(dirname "$PRD_PATH")" && pwd)/$(basename "$PRD_PATH")
cp "$PRD_ABS" "${WORKTREE_PATH}/prompted_plan.md"

echo "=== PRD Pipeline ==="
echo "Worktree: $WORKTREE_PATH"
echo "Branch:   $BRANCH"
echo "PRD:      ${WORKTREE_PATH}/prompted_plan.md"
echo "===================="

# --- Cleanup trap ---
cleanup() {
  echo ""
  echo "--- Session Info ---"
  echo "Worktree: $WORKTREE_PATH"
  echo "Branch:   $BRANCH"
  if [[ -f "${WORKTREE_PATH}/.prd-session.jsonl" ]]; then
    echo "Log:      ${WORKTREE_PATH}/.prd-session.jsonl"
    # Extract last session_id from log
    SESSION_ID=$(grep -o '"session_id":"[^"]*"' "${WORKTREE_PATH}/.prd-session.jsonl" \
      | tail -1 | cut -d'"' -f4 || true)
    [[ -n "$SESSION_ID" ]] && echo "Resume:   $0 $PRD_ABS --resume $SESSION_ID"
  fi
  echo "--------------------"
}
trap cleanup EXIT

# --- Delegate to Python runner ---
exec uv run python -m neura.orchestrator.prd_runner \
  "$WORKTREE_PATH" "${WORKTREE_PATH}/prompted_plan.md" "$@"
