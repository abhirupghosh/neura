#!/bin/bash
set -euo pipefail

# Agent Deploy & Watch CLI
#
# Standalone deploy and watch commands for agent isolation slots.
# These will be merged into agent-env.sh after PRD-1 completes.
#
# Usage:
#   ./scripts/agent-deploy.sh deploy <slot> [--from-branch <branch>] [--from-worktree <path>]
#   ./scripts/agent-deploy.sh watch <slot> [--service frontend|backend|all]
#
# The deploy command syncs code from a branch or worktree into an active agent
# slot, detects what changed, rebuilds only affected components, and verifies
# health. The watch command monitors for file changes and auto-rebuilds.

AGENTS_ROOT="/tmp/neura-agents"
PORT_REGISTRY="$AGENTS_ROOT/port-registry.json"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Reserved slot names that cannot be used
RESERVED_SLOTS=("production" "prod")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

die() {
    echo "Error: $*" >&2
    exit 1
}

pg_host() { echo "${POSTGRES_HOST:-localhost}"; }
pg_port() { echo "${POSTGRES_PORT:-5433}"; }
pg_user() { echo "${POSTGRES_USER:-neura}"; }
pg_password() { echo "${POSTGRES_PASSWORD:-neura-dev}"; }

postgres_database_url() {
    local db_name="$1"
    python3 - "$db_name" <<'PY'
import os
import sys
from urllib.parse import quote

db_name = sys.argv[1]
host = os.environ.get("POSTGRES_HOST") or "localhost"
port = os.environ.get("POSTGRES_PORT") or "5433"
user = os.environ.get("POSTGRES_USER") or "neura"
password = os.environ.get("POSTGRES_PASSWORD") or "neura-dev"
userinfo = quote(user, safe="")
if password:
    userinfo += ":" + quote(password, safe="")
print(f"postgresql+asyncpg://{userinfo}@{host}:{port}/{quote(db_name, safe='')}")
PY
}

validate_slot() {
    local slot="$1"
    for reserved in "${RESERVED_SLOTS[@]}"; do
        if [[ "$slot" == "$reserved" ]]; then
            die "Cannot use reserved slot name '$slot'. Use deploy-production.sh for production."
        fi
    done
}

read_ports_from_registry() {
    local slot="$1"
    if [[ ! -f "$PORT_REGISTRY" ]]; then
        die "Port registry not found at $PORT_REGISTRY. Is the slot active?"
    fi
    FE_PORT=$(python3 -c "
import json, sys
try:
    reg = json.load(open('$PORT_REGISTRY'))
    slot_data = reg.get('$slot', {})
    print(slot_data.get('frontend', slot_data.get('frontend_port', '')))
except Exception as e:
    print('', file=sys.stderr)
    sys.exit(1)
")
    BE_PORT=$(python3 -c "
import json, sys
try:
    reg = json.load(open('$PORT_REGISTRY'))
    slot_data = reg.get('$slot', {})
    print(slot_data.get('backend', slot_data.get('backend_port', '')))
except Exception as e:
    print('', file=sys.stderr)
    sys.exit(1)
")
    if [[ -z "$FE_PORT" || -z "$BE_PORT" ]]; then
        die "Could not read ports for slot '$slot' from registry."
    fi
}

# ---------------------------------------------------------------------------
# deploy command
# ---------------------------------------------------------------------------

cmd_deploy() {
    local slot="$1"
    local from_branch="${FROM_BRANCH:-}"
    local from_worktree="${FROM_WORKTREE:-}"
    local worktree="$AGENTS_ROOT/$slot"

    validate_slot "$slot"

    # 1. Validate slot exists and is active
    if [[ ! -f "$AGENTS_ROOT/$slot.lock" ]]; then
        die "Slot '$slot' is not active. Run 'agent-env.sh up $slot' first."
    fi

    if [[ ! -d "$worktree" ]]; then
        die "Slot worktree not found at $worktree."
    fi

    # 2. Read port info from registry
    read_ports_from_registry "$slot"
    local db_name="neura__${slot//-/_}"
    local database_url
    database_url="$(postgres_database_url "$db_name")"

    echo "Deploying to slot '$slot'..."
    echo "  Frontend port: $FE_PORT"
    echo "  Backend port:  $BE_PORT"
    echo "  Database:      $db_name"
    echo ""

    # 3. Apply changes to the slot's worktree
    if [[ -n "$from_worktree" ]]; then
        echo "Syncing from worktree: $from_worktree"
        if [[ ! -d "$from_worktree" ]]; then
            die "Source worktree not found: $from_worktree"
        fi
        # Copy changed files using rsync (only changed files, efficient)
        rsync -a --delete \
            --exclude='.next/' \
            --exclude='node_modules/' \
            --exclude='.venv/' \
            --exclude='__pycache__/' \
            --exclude='logs/' \
            --exclude='tmp/' \
            --exclude='.git/' \
            "$from_worktree/" "$worktree/"

    elif [[ -n "$from_branch" ]]; then
        echo "Updating to branch: $from_branch"
        (cd "$worktree" && git fetch origin && git checkout "$from_branch" && git pull origin "$from_branch")

    else
        echo "Redeploying current state..."
        (cd "$worktree" && git pull 2>/dev/null || true)
    fi

    # 4. Detect what changed to determine rebuild scope
    local needs_frontend_build=false
    local needs_backend_restart=false
    local needs_deps_install=false
    local needs_migration=false

    # When syncing from a worktree, rebuild everything (we can't diff reliably)
    if [[ -n "$from_worktree" ]]; then
        needs_frontend_build=true
        needs_backend_restart=true
        needs_deps_install=true
        needs_migration=true
    else
        # Check if we can diff against HEAD~1 (may not exist on first commit)
        if ! git -C "$worktree" rev-parse HEAD~1 >/dev/null 2>&1; then
            # Can't diff reliably, rebuild everything
            needs_frontend_build=true
            needs_backend_restart=true
            needs_deps_install=true
            needs_migration=true
        else
            # Check for frontend changes
            if [[ -n "$(cd "$worktree" && git diff --name-only HEAD~1 -- frontend/ 2>/dev/null)" ]]; then
                needs_frontend_build=true
            fi

            # Check for backend changes
            if [[ -n "$(cd "$worktree" && git diff --name-only HEAD~1 -- src/ 2>/dev/null)" ]]; then
                needs_backend_restart=true
            fi

            # Check for dependency changes
            if [[ -n "$(cd "$worktree" && git diff --name-only HEAD~1 -- \
                pyproject.toml uv.lock \
                frontend/package.json frontend/bun.lock 2>/dev/null)" ]]; then
                needs_deps_install=true
            fi

            # Check for migration changes
            if [[ -n "$(cd "$worktree" && git diff --name-only HEAD~1 -- \
                src/neura/db/migrations/ 2>/dev/null)" ]]; then
                needs_migration=true
            fi
        fi
    fi

    # 5. Install deps if needed
    if $needs_deps_install; then
        echo "Installing Python dependencies..."
        (cd "$worktree" && uv sync --quiet)
        if [[ -d "$worktree/frontend" ]]; then
            echo "Installing frontend dependencies..."
            (cd "$worktree/frontend" && bun install --frozen-lockfile)
        fi
    fi

    # 6. Run migrations if needed
    if $needs_migration; then
        if [[ -d "$worktree/src/neura/db/migrations" ]]; then
            echo "Running database migrations..."
            (cd "$worktree" && \
                PGHOST="$(pg_host)" PGPORT="$(pg_port)" PGUSER="$(pg_user)" PGPASSWORD="$(pg_password)" \
                DATABASE_URL="$database_url" uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head)
        fi
    fi

    # 7. Build frontend if needed
    if $needs_frontend_build && [[ -d "$worktree/frontend" ]]; then
        echo "Building frontend..."
        (cd "$worktree/frontend" && BACKEND_URL="http://127.0.0.1:$BE_PORT" bun run build)
    fi

    # 8. Restart affected services via PM2
    if $needs_frontend_build; then
        echo "Restarting frontend..."
        pm2 restart "agent-${slot}-frontend" 2>/dev/null || true
    fi

    if $needs_backend_restart; then
        echo "Restarting backend and worker..."
        pm2 restart "agent-${slot}-api" 2>/dev/null || true
        pm2 restart "agent-${slot}-worker" 2>/dev/null || true
    fi

    # 9. Wait for backend health check
    echo ""
    echo "Verifying deployment..."
    local retries=30
    while ! curl -sf "http://127.0.0.1:$BE_PORT/health" > /dev/null 2>&1; do
        retries=$((retries - 1))
        if [[ $retries -le 0 ]]; then
            echo "WARNING: Backend health check failed after deploy."
            echo "  Check logs: pm2 logs agent-${slot}-api"
            exit 1
        fi
        sleep 1
    done

    # 10. Run smoke test
    echo "Running smoke test..."
    local health_response
    health_response=$(curl -sf "http://127.0.0.1:$BE_PORT/health" || echo "")
    if [[ "$health_response" == *'"ok"'* ]] || [[ "$health_response" == *'"status"'* ]]; then
        echo "  Health check passed"
    elif [[ -n "$health_response" ]]; then
        echo "  WARNING: Unexpected health response: $health_response"
    fi

    echo ""
    echo "Deployment complete for slot '$slot'"
    echo "  Frontend: http://127.0.0.1:$FE_PORT"
    echo "  Backend:  http://127.0.0.1:$BE_PORT"
    echo "  Swagger:  http://127.0.0.1:$BE_PORT/docs"
}

# ---------------------------------------------------------------------------
# watch command
# ---------------------------------------------------------------------------

cmd_watch() {
    local slot="$1"
    local service="${SERVICE:-all}"
    local worktree="$AGENTS_ROOT/$slot"

    validate_slot "$slot"

    # Validate slot
    if [[ ! -f "$AGENTS_ROOT/$slot.lock" ]]; then
        die "Slot '$slot' is not active."
    fi

    if [[ ! -d "$worktree" ]]; then
        die "Slot worktree not found at $worktree."
    fi

    echo "Watching slot '$slot' for changes (Ctrl+C to stop)..."
    echo "  Watching: $worktree"
    echo "  Service:  $service"
    echo ""

    # Use inotifywait if available, fall back to polling
    if command -v inotifywait > /dev/null 2>&1; then
        _watch_inotify "$slot" "$worktree" "$service"
    else
        echo "Note: inotifywait not found, using polling (3s interval)."
        echo "  Install inotify-tools for instant change detection."
        echo ""
        _watch_poll "$slot" "$worktree" "$service"
    fi
}

_watch_inotify() {
    local slot="$1" worktree="$2" service="$3"

    # Build list of directories to watch based on service filter
    local watch_dirs=()
    if [[ "$service" == "all" || "$service" == "backend" ]]; then
        [[ -d "$worktree/src" ]] && watch_dirs+=("$worktree/src/")
    fi
    if [[ "$service" == "all" || "$service" == "frontend" ]]; then
        [[ -d "$worktree/frontend/src" ]] && watch_dirs+=("$worktree/frontend/src/")
    fi

    if [[ ${#watch_dirs[@]} -eq 0 ]]; then
        die "No source directories found to watch."
    fi

    while true; do
        inotifywait -r -q \
            --exclude '(\.next|node_modules|__pycache__|\.git|logs|tmp)' \
            -e modify,create,delete \
            "${watch_dirs[@]}" 2>/dev/null

        echo "[$(date +%H:%M:%S)] Change detected, rebuilding..."
        FROM_BRANCH="" FROM_WORKTREE="" cmd_deploy "$slot" || true
        echo "[$(date +%H:%M:%S)] Ready."
        echo ""
    done
}

_watch_poll() {
    local slot="$1" worktree="$2" service="$3"
    local last_hash=""

    # Build find paths based on service filter
    local find_paths=()
    if [[ "$service" == "all" || "$service" == "backend" ]]; then
        [[ -d "$worktree/src" ]] && find_paths+=("$worktree/src")
    fi
    if [[ "$service" == "all" || "$service" == "frontend" ]]; then
        [[ -d "$worktree/frontend/src" ]] && find_paths+=("$worktree/frontend/src")
    fi

    if [[ ${#find_paths[@]} -eq 0 ]]; then
        die "No source directories found to watch."
    fi

    while true; do
        # Compute a hash of all source files
        local current_hash
        current_hash=$(find "${find_paths[@]}" \
            \( -name '*.py' -o -name '*.ts' -o -name '*.tsx' -o -name '*.js' -o -name '*.jsx' \) \
            2>/dev/null | sort | xargs md5sum 2>/dev/null | md5sum | cut -d' ' -f1)

        if [[ "$current_hash" != "$last_hash" ]] && [[ -n "$last_hash" ]]; then
            echo "[$(date +%H:%M:%S)] Change detected, rebuilding..."
            FROM_BRANCH="" FROM_WORKTREE="" cmd_deploy "$slot" || true
            echo "[$(date +%H:%M:%S)] Ready."
            echo ""
        fi

        last_hash="$current_hash"
        sleep 3
    done
}

# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

usage() {
    cat <<'USAGE'
Agent Deploy & Watch CLI

Usage:
  agent-deploy.sh deploy <slot> [--from-branch <branch>] [--from-worktree <path>]
  agent-deploy.sh watch <slot> [--service frontend|backend|all]
  agent-deploy.sh help

Commands:
  deploy    Deploy code changes to an active agent slot
  watch     Watch for file changes and auto-rebuild

Options:
  --from-branch <branch>     Deploy from a specific git branch
  --from-worktree <path>     Deploy from a Claude Code worktree path
  --service <name>           Watch filter: frontend, backend, or all (default: all)

Note: These commands will be merged into agent-env.sh after PRD-1 completes.
USAGE
}

main() {
    if [[ $# -lt 1 ]]; then
        usage
        exit 1
    fi

    local command="$1"
    shift

    case "$command" in
        deploy)
            if [[ $# -lt 1 ]]; then
                die "Usage: agent-deploy.sh deploy <slot> [--from-branch <branch>] [--from-worktree <path>]"
            fi
            local slot="$1"
            shift

            FROM_BRANCH=""
            FROM_WORKTREE=""

            while [[ $# -gt 0 ]]; do
                case $1 in
                    --from-branch)
                        FROM_BRANCH="$2"
                        shift 2
                        ;;
                    --from-worktree)
                        FROM_WORKTREE="$2"
                        shift 2
                        ;;
                    *)
                        die "Unknown option: $1"
                        ;;
                esac
            done

            cmd_deploy "$slot"
            ;;

        watch)
            if [[ $# -lt 1 ]]; then
                die "Usage: agent-deploy.sh watch <slot> [--service frontend|backend|all]"
            fi
            local slot="$1"
            shift

            SERVICE="all"

            while [[ $# -gt 0 ]]; do
                case $1 in
                    --service)
                        SERVICE="$2"
                        shift 2
                        ;;
                    *)
                        die "Unknown option: $1"
                        ;;
                esac
            done

            cmd_watch "$slot"
            ;;

        help|--help|-h)
            usage
            exit 0
            ;;

        *)
            die "Unknown command: $command. Run 'agent-deploy.sh help' for usage."
            ;;
    esac
}

main "$@"
