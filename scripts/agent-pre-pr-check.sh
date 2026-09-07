#!/bin/bash
set -euo pipefail

# Agent Pre-PR Check
#
# Deploys to the agent's slot, runs health checks and basic smoke tests,
# and reports pass/fail. Intended to be run by agents before creating a PR.
#
# Usage:
#   ./scripts/agent-pre-pr-check.sh <slot> [--from-worktree <path>]
#
# Exit codes:
#   0 — All checks passed, ready for PR
#   1 — One or more checks failed

if [[ $# -lt 1 ]]; then
    echo "Usage: agent-pre-pr-check.sh <slot> [--from-worktree <path>]"
    exit 1
fi

SLOT="$1"
shift
FROM_WORKTREE=""

while [[ $# -gt 0 ]]; do
    case $1 in
        --from-worktree) FROM_WORKTREE="$2"; shift 2 ;;
        *) echo "Error: Unknown argument: $1" >&2; exit 1 ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENTS_ROOT="/tmp/neura-agents"
PORT_REGISTRY="$AGENTS_ROOT/port-registry.json"
AGENT_DEPLOY="$SCRIPT_DIR/agent-deploy.sh"
AGENT_ENV="$SCRIPT_DIR/agent-env.sh"

echo "==================================="
echo "  Pre-PR Check -- Slot: $SLOT"
echo "==================================="
echo ""

# ---------------------------------------------------------------------------
# Step 1: Ensure slot is running (or create it)
# ---------------------------------------------------------------------------

if [[ ! -f "$AGENTS_ROOT/$SLOT.lock" ]]; then
    echo "Step 1: Creating agent environment..."
    if [[ -x "$AGENT_ENV" ]]; then
        if [[ -n "$FROM_WORKTREE" ]]; then
            "$AGENT_ENV" up "$SLOT" --branch "$(cd "$FROM_WORKTREE" && git branch --show-current 2>/dev/null || echo HEAD)"
        else
            "$AGENT_ENV" up "$SLOT"
        fi
    else
        echo "Error: Slot '$SLOT' is not active and agent-env.sh is not available." >&2
        echo "  Create the slot first: ./scripts/agent-env.sh up $SLOT" >&2
        exit 1
    fi
else
    echo "Step 1: Slot already active"
fi

# ---------------------------------------------------------------------------
# Step 2: Deploy latest changes
# ---------------------------------------------------------------------------

echo ""
echo "Step 2: Deploying changes..."
if [[ -n "$FROM_WORKTREE" ]]; then
    "$AGENT_DEPLOY" deploy "$SLOT" --from-worktree "$FROM_WORKTREE"
else
    "$AGENT_DEPLOY" deploy "$SLOT"
fi

# With an explicit source, deploy copies that worktree; otherwise it pulls the
# slot branch. Check after deploy so evidence covers any newly pulled commit.
SOURCE_WORKTREE="${FROM_WORKTREE:-$AGENTS_ROOT/$SLOT}"
echo "Checking PR Lens evidence for the deployed source..."
(cd "$SOURCE_WORKTREE" && bash "$SCRIPT_DIR/pr-lens-pre-pr.sh" "${PR_LENS_BASE_REF:-origin/main}")

# ---------------------------------------------------------------------------
# Step 3: Read port info from registry
# ---------------------------------------------------------------------------

backend_port=""
frontend_port=""

if [[ -f "$PORT_REGISTRY" ]]; then
    backend_port=$(python3 -c "
import json, sys
try:
    reg = json.load(open('$PORT_REGISTRY'))
    slot_data = reg.get('$SLOT', {})
    print(slot_data.get('backend', slot_data.get('backend_port', '')))
except Exception:
    pass
" 2>/dev/null || true)
    frontend_port=$(python3 -c "
import json, sys
try:
    reg = json.load(open('$PORT_REGISTRY'))
    slot_data = reg.get('$SLOT', {})
    print(slot_data.get('frontend', slot_data.get('frontend_port', '')))
except Exception:
    pass
" 2>/dev/null || true)
fi

if [[ -z "$backend_port" || -z "$frontend_port" ]]; then
    echo "Error: Could not read ports for slot '$SLOT' from registry." >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Step 4: Health checks
# ---------------------------------------------------------------------------

echo ""
echo "Step 3: Running health checks..."

PASS=0
FAIL=0

check() {
    local name="$1"
    local cmd="$2"
    if eval "$cmd" > /dev/null 2>&1; then
        echo "  PASS: $name"
        PASS=$((PASS + 1))
    else
        echo "  FAIL: $name"
        FAIL=$((FAIL + 1))
    fi
}

check "Backend health" "curl -sf http://127.0.0.1:$backend_port/health"
check "Frontend responds" "curl -sf -o /dev/null http://127.0.0.1:$frontend_port"
check "Swagger UI loads" "curl -sf -o /dev/null http://127.0.0.1:$backend_port/docs"
check "OpenAPI schema loads" "curl -sf http://127.0.0.1:$backend_port/openapi.json"

# ---------------------------------------------------------------------------
# Step 5: Run unit tests in the slot's worktree
# ---------------------------------------------------------------------------

echo ""
echo "Step 4: Running unit tests..."
WORKTREE="$AGENTS_ROOT/$SLOT"
if [[ -d "$WORKTREE" ]]; then
    if (cd "$WORKTREE" && uv run pytest tests/ -x -q --tb=short 2>&1); then
        echo "  PASS: Unit tests passed"
        PASS=$((PASS + 1))
    else
        echo "  FAIL: Unit tests failed"
        FAIL=$((FAIL + 1))
    fi
else
    echo "  SKIP: Worktree not found at $WORKTREE"
fi

# ---------------------------------------------------------------------------
# Step 6: Lint check
# ---------------------------------------------------------------------------

echo ""
echo "Step 5: Running lint checks..."
if [[ -d "$WORKTREE" ]]; then
    if (cd "$WORKTREE" && uv run ruff check src tests 2>&1); then
        echo "  PASS: Lint checks passed"
        PASS=$((PASS + 1))
    else
        echo "  FAIL: Lint checks failed"
        FAIL=$((FAIL + 1))
    fi
else
    echo "  SKIP: Worktree not found at $WORKTREE"
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

TOTAL=$((PASS + FAIL))
echo ""
echo "==================================="
if [[ $FAIL -eq 0 ]]; then
    echo "  All checks passed ($PASS/$TOTAL)"
    echo "  Ready to create PR."
    echo "==================================="
    exit 0
else
    echo "  $FAIL check(s) failed ($PASS/$TOTAL)"
    echo "  Fix issues before creating PR."
    echo ""
    echo "  Logs: pm2 logs ${SLOT}-api"
    echo "==================================="
    exit 1
fi
