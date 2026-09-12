#!/bin/bash
# agent-env.sh — Manage isolated agent environments for Neura.
#
# Usage:
#   ./scripts/agent-env.sh <command> [options]
#
# Commands:
#   up <slot> [--branch <branch>] [--force]   Provision a new agent environment
#   down <slot> [--drop-db]                    Tear down an agent environment
#   rebuild <slot> [--service frontend|backend|all]  Rebuild and restart
#   status                                     Show all environments with health
#   list                                       List registered agent slots
#   logs <slot> [--follow] [--service frontend|api|worker]  View logs
#   cleanup [--max-age <hours>]                Remove stale environments

set -euo pipefail

AGENTS_ROOT="/tmp/neura-agents"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REGISTRY_FILE="$AGENTS_ROOT/port-registry.json"
PM2_CONFIG_DIR="$AGENTS_ROOT/pm2"
PORT_BASE=7901
PORT_STEP=10

# ──────────────────────────────────────────────
# Source .env from repo root for shared secrets
# ──────────────────────────────────────────────
if [[ -f "$REPO_ROOT/.env" ]]; then
    # Read .env safely, handling values with special characters
    while IFS= read -r line || [[ -n "$line" ]]; do
        # Skip comments and blank lines
        [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
        # Only export lines matching KEY=VALUE pattern
        if [[ "$line" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
            export "${line?}"
        fi
    done < "$REPO_ROOT/.env"
fi

# ──────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────

log_info()  { echo "[INFO]  $*"; }
log_error() { echo "[ERROR] $*" >&2; }
log_ok()    { echo "[OK]    $*"; }

pg_host() { echo "${POSTGRES_HOST:-localhost}"; }
pg_port() { echo "${POSTGRES_PORT:-5433}"; }
pg_user() { echo "${POSTGRES_USER:-neura}"; }
pg_password() { echo "${POSTGRES_PASSWORD:-neura-dev}"; }

pm2_config_path() {
    local slot="$1"
    echo "$PM2_CONFIG_DIR/ecosystem.agent-$slot.config.js"
}

json_quote() {
    python3 -c 'import json, sys; print(json.dumps(sys.argv[1]))' "$1"
}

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

ensure_agents_root() {
    mkdir -p "$AGENTS_ROOT"
}

validate_slot_name() {
    local slot="$1"
    if [[ ! "$slot" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
        log_error "Slot name must be lowercase alphanumeric with hyphens: '$slot'"
        exit 1
    fi
}

# ──────────────────────────────────────────────
# Port Registry
# ──────────────────────────────────────────────

ensure_registry() {
    ensure_agents_root
    if [[ ! -f "$REGISTRY_FILE" ]]; then
        echo '{}' > "$REGISTRY_FILE"
    fi
}

allocate_ports() {
    local slot="$1"
    local branch="${2:-HEAD}"
    ensure_registry

    # Check if slot already has ports
    local existing
    existing=$(python3 -c "
import json, sys
with open('$REGISTRY_FILE') as f:
    reg = json.load(f)
if '$slot' in reg:
    print(str(reg['$slot']['frontend_port']) + ':' + str(reg['$slot']['backend_port']))
" 2>/dev/null || true)

    if [[ -n "$existing" ]]; then
        echo "$existing"
        return
    fi

    # Allocate next available port pair (increments of PORT_STEP from PORT_BASE)
    python3 -c "
import json, sys
from datetime import datetime, timezone

with open('$REGISTRY_FILE') as f:
    reg = json.load(f)

used_fe_ports = {info['frontend_port'] for info in reg.values()}

port = $PORT_BASE
while port in used_fe_ports or (port + 1) in {info.get('backend_port') for info in reg.values()}:
    port += $PORT_STEP

reg['$slot'] = {
    'frontend_port': port,
    'backend_port': port + 1,
    'branch': '$branch',
    'created_at': datetime.now(timezone.utc).isoformat(),
}

import tempfile, os
tmp = tempfile.NamedTemporaryFile(mode='w', dir='$AGENTS_ROOT', suffix='.tmp', delete=False)
json.dump(reg, tmp, indent=2)
tmp.close()
os.replace(tmp.name, '$REGISTRY_FILE')

print(str(port) + ':' + str(port + 1))
"
}

read_ports_from_registry() {
    local slot="$1"
    ensure_registry
    python3 -c "
import json, sys
with open('$REGISTRY_FILE') as f:
    reg = json.load(f)
if '$slot' not in reg:
    print('ERROR: Slot $slot not in port registry', file=sys.stderr)
    sys.exit(1)
print(str(reg['$slot']['frontend_port']) + ':' + str(reg['$slot']['backend_port']))
"
}

remove_from_registry() {
    local slot="$1"
    ensure_registry
    python3 -c "
import json, tempfile, os

with open('$REGISTRY_FILE') as f:
    reg = json.load(f)

reg.pop('$slot', None)

tmp = tempfile.NamedTemporaryFile(mode='w', dir='$AGENTS_ROOT', suffix='.tmp', delete=False)
json.dump(reg, tmp, indent=2)
tmp.close()
os.replace(tmp.name, '$REGISTRY_FILE')
"
}

# ──────────────────────────────────────────────
# Lockfile
# ──────────────────────────────────────────────

write_lockfile() {
    local slot="$1" branch="$2" worktree="$3" fe_port="$4" be_port="$5"
    cat > "$AGENTS_ROOT/$slot.lock" <<EOF
slot=$slot
pid=$$
created=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
branch=$branch
worktree=$worktree
frontend_port=$fe_port
backend_port=$be_port
EOF
}

check_lockfile() {
    local slot="$1"
    if [[ -f "$AGENTS_ROOT/$slot.lock" ]]; then
        return 0  # Lock exists
    fi
    return 1  # No lock
}

# ──────────────────────────────────────────────
# PM2 Config Generator
# ──────────────────────────────────────────────

generate_pm2_config() {
    local slot="$1" worktree="$2" fe_port="$3" be_port="$4" db_name="$5"
    ensure_agents_root
    mkdir -p "$PM2_CONFIG_DIR"
    local config_path
    config_path="$(pm2_config_path "$slot")"
    local database_url pg_host_value pg_port_value pg_user_value pg_password_value
    database_url="$(postgres_database_url "$db_name")"
    pg_host_value="$(pg_host)"
    pg_port_value="$(pg_port)"
    pg_user_value="$(pg_user)"
    pg_password_value="$(pg_password)"
    local database_url_js pg_host_js pg_port_js pg_user_js pg_password_js db_name_js
    database_url_js="$(json_quote "$database_url")"
    pg_host_js="$(json_quote "$pg_host_value")"
    pg_port_js="$(json_quote "$pg_port_value")"
    pg_user_js="$(json_quote "$pg_user_value")"
    pg_password_js="$(json_quote "$pg_password_value")"
    db_name_js="$(json_quote "$db_name")"

    cat > "$config_path" << PMEOF
// Auto-generated by agent-env.sh — do not edit manually
// Slot: $slot | Frontend: $fe_port | Backend: $be_port | DB: $db_name
module.exports = {
  apps: [
    {
      name: "agent-${slot}-frontend",
      script: "bun",
      args: "run start",
      cwd: "${worktree}/frontend",
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,
      watch: false,
      merge_logs: true,
      max_memory_restart: "512M",
      out_file: "${worktree}/logs/frontend-out.log",
      error_file: "${worktree}/logs/frontend-error.log",
      env: {
        NODE_ENV: "production",
        PORT: "${fe_port}",
        BACKEND_URL: "http://127.0.0.1:${be_port}",
        NEXTAUTH_SECRET: process.env.NEXTAUTH_SECRET,
        NEXTAUTH_URL: "http://127.0.0.1:${fe_port}",
        API_AUTH_TOKEN: process.env.API_AUTH_TOKEN,
      },
    },
    {
      name: "agent-${slot}-api",
      script: "uv",
      args: "run uvicorn neura.main:app --host 127.0.0.1 --port ${be_port}",
      cwd: "${worktree}",
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,
      watch: false,
      merge_logs: true,
      max_memory_restart: "512M",
      out_file: "${worktree}/logs/api-out.log",
      error_file: "${worktree}/logs/api-error.log",
      env: {
        NODE_ENV: "production",
        LOG_LEVEL: "DEBUG",
        CLAUDECODE: "",
        DATABASE_URL: ${database_url_js},
        POSTGRES_HOST: ${pg_host_js},
        POSTGRES_PORT: ${pg_port_js},
        POSTGRES_USER: ${pg_user_js},
        POSTGRES_PASSWORD: ${pg_password_js},
        POSTGRES_DATABASE: ${db_name_js},
        REDIS_KEY_PREFIX: "${slot}",
        WORK_DIR: "${worktree}/tmp/neura-work",
        BARE_CLONE_PATH: "${worktree}/tmp/neura-work/bare",
        WORKTREES_PATH: "${worktree}/tmp/neura-work/worktrees",
        BROWSER_TEST_ARTIFACTS_DIR: "${worktree}/tmp/neura-work/browser-artifacts",
        AGENT_SLOT: "${slot}",
        BACKEND_PORT: "${be_port}",
        // Local slots serve Swagger; agent-pre-pr-check.sh curls /docs + /openapi.json.
        NEURA_API_DOCS_ENABLED: "true",
      },
    },
    {
      name: "agent-${slot}-worker",
      script: "uv",
      args: "run python -m neura.queue.run_worker",
      cwd: "${worktree}",
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,
      watch: false,
      merge_logs: true,
      max_memory_restart: "512M",
      out_file: "${worktree}/logs/worker-out.log",
      error_file: "${worktree}/logs/worker-error.log",
      env: {
        NODE_ENV: "production",
        LOG_LEVEL: "DEBUG",
        CLAUDECODE: "",
        DATABASE_URL: ${database_url_js},
        POSTGRES_HOST: ${pg_host_js},
        POSTGRES_PORT: ${pg_port_js},
        POSTGRES_USER: ${pg_user_js},
        POSTGRES_PASSWORD: ${pg_password_js},
        POSTGRES_DATABASE: ${db_name_js},
        REDIS_KEY_PREFIX: "${slot}",
        WORK_DIR: "${worktree}/tmp/neura-work",
        BARE_CLONE_PATH: "${worktree}/tmp/neura-work/bare",
        WORKTREES_PATH: "${worktree}/tmp/neura-work/worktrees",
        BROWSER_TEST_ARTIFACTS_DIR: "${worktree}/tmp/neura-work/browser-artifacts",
        PATH: process.env.HOME + "/bin:" + process.env.PATH,
        AGENT_BROWSER_PATH: process.env.HOME + "/bin/agent-browser",
        AGENT_SLOT: "${slot}",
        BACKEND_PORT: "${be_port}",
      },
    },
  ],
};
PMEOF

    log_info "Generated PM2 config: $config_path"
}

# ──────────────────────────────────────────────
# Commands
# ──────────────────────────────────────────────

cmd_up() {
    local slot="$1"
    local branch="${BRANCH:-HEAD}"
    local force="${FORCE:-false}"

    validate_slot_name "$slot"
    ensure_agents_root

    local worktree="$AGENTS_ROOT/$slot"

    # Check lockfile
    if check_lockfile "$slot"; then
        if [[ "$force" == "true" ]]; then
            log_info "Force mode: tearing down existing slot '$slot' first"
            cmd_down "$slot"
        else
            log_error "Slot '$slot' is already active. Use --force to replace."
            exit 1
        fi
    fi

    # Allocate ports
    local ports fe_port be_port
    ports=$(allocate_ports "$slot" "$branch")
    fe_port="${ports%%:*}"
    be_port="${ports##*:}"

    log_info "Allocated ports: frontend=$fe_port, backend=$be_port"

    # Create git worktree
    log_info "Creating worktree at $worktree from $branch..."
    git worktree add "$worktree" "$branch" 2>/dev/null || \
        git worktree add -b "agent/$slot" "$worktree" "$branch"

    # Install backend deps
    log_info "Installing backend dependencies..."
    (cd "$worktree" && uv sync --quiet)

    # Install frontend deps (if frontend exists)
    if [[ -d "$worktree/frontend" ]]; then
        log_info "Installing frontend dependencies..."
        (cd "$worktree/frontend" && bun install --frozen-lockfile 2>/dev/null || bun install)
    fi

    # Create Postgres database
    local db_name="neura__${slot//-/_}"
    local database_url
    database_url="$(postgres_database_url "$db_name")"
    log_info "Creating database $db_name..."
    PGHOST="$(pg_host)" PGPORT="$(pg_port)" PGUSER="$(pg_user)" PGPASSWORD="$(pg_password)" \
        createdb "$db_name" 2>/dev/null || log_info "Postgres not available — skipping database creation"

    # Run migrations
    log_info "Running migrations..."
    (cd "$worktree" && \
        PGHOST="$(pg_host)" PGPORT="$(pg_port)" PGUSER="$(pg_user)" PGPASSWORD="$(pg_password)" \
        DATABASE_URL="$database_url" uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head) \
        2>/dev/null || log_info "Migration skipped (DB may not be available)"

    # Build frontend (if exists)
    if [[ -d "$worktree/frontend" ]]; then
        log_info "Building frontend (BACKEND_URL=http://127.0.0.1:$be_port)..."
        (cd "$worktree/frontend" && BACKEND_URL="http://127.0.0.1:$be_port" bun run build) \
            2>/dev/null || log_info "Frontend build skipped"
    fi

    # Create log directory
    mkdir -p "$worktree/logs"

    # Create per-slot work directories
    mkdir -p "$worktree/tmp/neura-work"/{bare,worktrees,browser-artifacts}

    # Ensure pm2-logrotate is installed
    pm2 describe pm2-logrotate > /dev/null 2>&1 || {
        log_info "Installing pm2-logrotate..."
        pm2 install pm2-logrotate 2>/dev/null || true
        pm2 set pm2-logrotate:max_size 50M 2>/dev/null || true
        pm2 set pm2-logrotate:retain 5 2>/dev/null || true
        pm2 set pm2-logrotate:compress true 2>/dev/null || true
    }

    # Generate PM2 config
    generate_pm2_config "$slot" "$worktree" "$fe_port" "$be_port" "$db_name"

    # Start PM2 processes
    log_info "Starting services..."
    pm2 start "$(pm2_config_path "$slot")"

    # Write lockfile
    write_lockfile "$slot" "$branch" "$worktree" "$fe_port" "$be_port"

    # Wait for health check
    log_info "Waiting for backend health check..."
    local retries=30
    while ! curl -sf "http://127.0.0.1:$be_port/health" > /dev/null 2>&1; do
        retries=$((retries - 1))
        if [[ $retries -le 0 ]]; then
            log_info "Warning: Backend did not become healthy within 30s"
            break
        fi
        sleep 1
    done

    # Print summary
    echo ""
    echo "======================================="
    echo "  AGENT ENVIRONMENT -- $slot"
    echo "======================================="
    echo ""
    echo "  Frontend URL:   http://127.0.0.1:$fe_port"
    echo "  Backend URL:    http://127.0.0.1:$be_port"
    echo "  Swagger UI:     http://127.0.0.1:$be_port/docs"
    echo "  Health Check:   http://127.0.0.1:$be_port/health"
    echo ""
    echo "  Worktree:       $worktree"
    echo "  Logs:           $worktree/logs/"
    echo ""
    echo "  Postgres DB:    $db_name"
    echo "  Redis Prefix:   $slot"
    echo ""
    echo "  Commands:"
    echo "    Rebuild:      $0 rebuild $slot"
    echo "    Logs:         $0 logs $slot --follow"
    echo "    Restart API:  pm2 restart agent-${slot}-api"
    echo "    Tear down:    $0 down $slot"
    echo "======================================="
}

cmd_down() {
    local slot="$1"
    local drop_db="${DROP_DB:-false}"

    validate_slot_name "$slot"
    log_info "Tearing down agent environment: $slot"

    # Stop PM2 processes (ignore errors if already stopped)
    pm2 delete "agent-${slot}-frontend" "agent-${slot}-api" "agent-${slot}-worker" 2>/dev/null || true

    # Remove generated PM2 config
    rm -f "$(pm2_config_path "$slot")"
    rm -f "$REPO_ROOT/ecosystem.agent-$slot.config.js"

    # Flush Redis keys with this prefix
    redis-cli --scan --pattern "${slot}:*" | xargs -r redis-cli DEL 2>/dev/null || true

    # Optionally drop database
    if [[ "$drop_db" == "true" ]]; then
        local db_name="neura__${slot//-/_}"
        log_info "Dropping database $db_name..."
        PGHOST="$(pg_host)" PGPORT="$(pg_port)" PGUSER="$(pg_user)" PGPASSWORD="$(pg_password)" \
            dropdb --if-exists "$db_name" 2>/dev/null || true
    fi

    # Remove git worktree
    local worktree="$AGENTS_ROOT/$slot"
    if [[ -d "$worktree" ]]; then
        git worktree remove "$worktree" --force 2>/dev/null || rm -rf "$worktree"
    fi

    # Remove lockfile
    rm -f "$AGENTS_ROOT/$slot.lock"

    # Remove from port registry
    remove_from_registry "$slot"

    log_ok "Agent environment '$slot' torn down."
}

cmd_rebuild() {
    local slot="$1"
    local service="${SERVICE:-all}"
    local worktree="$AGENTS_ROOT/$slot"

    validate_slot_name "$slot"

    if ! check_lockfile "$slot"; then
        log_error "Slot '$slot' is not active. Run 'up' first."
        exit 1
    fi

    # Read ports from registry
    local ports fe_port be_port
    ports=$(read_ports_from_registry "$slot")
    fe_port="${ports%%:*}"
    be_port="${ports##*:}"

    if [[ "$service" == "frontend" || "$service" == "all" ]]; then
        if [[ -d "$worktree/frontend" ]]; then
            log_info "Rebuilding frontend..."
            (cd "$worktree/frontend" && bun install --frozen-lockfile 2>/dev/null || true)
            (cd "$worktree/frontend" && BACKEND_URL="http://127.0.0.1:$be_port" bun run build)
            pm2 restart "agent-${slot}-frontend"
        fi
    fi

    if [[ "$service" == "backend" || "$service" == "all" ]]; then
        log_info "Reinstalling backend dependencies..."
        (cd "$worktree" && uv sync --quiet)
        log_info "Restarting backend..."
        pm2 restart "agent-${slot}-api" "agent-${slot}-worker"
    fi

    log_ok "Rebuild complete for slot '$slot'"
}

cmd_status() {
    printf "%-20s %-18s %-18s %-12s %-20s %s\n" \
        "SLOT" "FRONTEND" "BACKEND" "WORKER" "DATABASE" "BRANCH"
    printf "%-20s %-18s %-18s %-12s %-20s %s\n" \
        "----" "--------" "-------" "------" "--------" "------"

    # Production
    local prod_fe prod_be prod_wk
    if curl -sf http://127.0.0.1:7891 > /dev/null 2>&1; then
        prod_fe=":7891 OK"
    else
        prod_fe=":7891 DOWN"
    fi
    if curl -sf http://127.0.0.1:7892/health > /dev/null 2>&1; then
        prod_be=":7892 OK"
    else
        prod_be=":7892 DOWN"
    fi
    if pm2 show neura-worker > /dev/null 2>&1; then
        prod_wk="running"
    else
        prod_wk="stopped"
    fi
    printf "%-20s %-18s %-18s %-12s %-20s %s\n" \
        "(production)" "$prod_fe" "$prod_be" "$prod_wk" "neura" "main"

    # Agent slots
    for lockfile in "$AGENTS_ROOT"/*.lock; do
        [[ -f "$lockfile" ]] || continue
        local slot branch
        slot=$(grep "^slot=" "$lockfile" | cut -d= -f2)
        branch=$(grep "^branch=" "$lockfile" | cut -d= -f2)

        local ports fe_port be_port
        ports=$(read_ports_from_registry "$slot" 2>/dev/null) || continue
        fe_port="${ports%%:*}"
        be_port="${ports##*:}"

        local fe_status be_status wk_status
        if curl -sf "http://127.0.0.1:$fe_port" > /dev/null 2>&1; then
            fe_status=":$fe_port OK"
        else
            fe_status=":$fe_port DOWN"
        fi
        if curl -sf "http://127.0.0.1:$be_port/health" > /dev/null 2>&1; then
            be_status=":$be_port OK"
        else
            be_status=":$be_port DOWN"
        fi
        if pm2 show "agent-${slot}-worker" > /dev/null 2>&1; then
            wk_status="running"
        else
            wk_status="stopped"
        fi

        local db_name="neura__${slot//-/_}"
        printf "%-20s %-18s %-18s %-12s %-20s %s\n" \
            "$slot" "$fe_status" "$be_status" "$wk_status" "$db_name" "$branch"
    done
}

cmd_list() {
    echo "Active agent environments:"
    echo ""
    if [[ ! -f "$REGISTRY_FILE" ]]; then
        echo "  (none)"
        return
    fi
    python3 -c "
import json, sys
with open('$REGISTRY_FILE') as f:
    reg = json.load(f)
if not reg:
    print('  (none)')
    sys.exit(0)
for slot, info in sorted(reg.items()):
    fe = info.get('frontend_port', '?')
    be = info.get('backend_port', '?')
    br = info.get('branch', '?')
    ts = info.get('created_at', '?')
    print(f'  {slot}: frontend=:{fe} backend=:{be} branch={br} created={ts}')
"
}

cmd_logs() {
    local slot="$1"
    local follow="${FOLLOW:-false}"
    local service="${SERVICE:-api}"
    local worktree="$AGENTS_ROOT/$slot"

    validate_slot_name "$slot"

    # Map service shorthand to log filenames
    local logfile
    case "$service" in
        api|backend)    logfile="$worktree/logs/api-error.log" ;;
        frontend)       logfile="$worktree/logs/frontend-error.log" ;;
        worker)         logfile="$worktree/logs/worker-error.log" ;;
        *)              log_error "Unknown service: $service (use frontend, api, or worker)"
                        exit 1 ;;
    esac

    if [[ ! -f "$logfile" ]]; then
        log_error "No log file found at $logfile"
        exit 1
    fi

    if [[ "$follow" == "true" ]]; then
        tail -f "$logfile"
    else
        tail -100 "$logfile"
    fi
}

cmd_cleanup() {
    local max_age_hours="${MAX_AGE:-24}"
    local max_age_secs=$((max_age_hours * 3600))
    local now
    now=$(date +%s)
    local cleaned=0

    for lockfile in "$AGENTS_ROOT"/*.lock; do
        [[ -f "$lockfile" ]] || continue
        local created
        created=$(stat -c %Y "$lockfile" 2>/dev/null || stat -f %m "$lockfile" 2>/dev/null || echo 0)
        local age=$((now - created))

        if [[ $age -gt $max_age_secs ]]; then
            local slot
            slot=$(grep "^slot=" "$lockfile" | cut -d= -f2)
            log_info "Cleaning up stale slot '$slot' (age: $((age / 3600))h)..."
            cmd_down "$slot"
            cleaned=$((cleaned + 1))
        fi
    done

    if [[ $cleaned -eq 0 ]]; then
        log_info "No stale environments found (max age: ${max_age_hours}h)"
    else
        log_ok "Cleaned up $cleaned stale environment(s)"
    fi
}

# ──────────────────────────────────────────────
# Argument Parsing
# ──────────────────────────────────────────────

usage() {
    cat <<EOF
Usage: $(basename "$0") <command> [options]

Commands:
  up <slot> [--branch <branch>] [--force]          Provision agent environment
  down <slot> [--drop-db]                           Tear down agent environment
  rebuild <slot> [--service frontend|backend|all]   Rebuild and restart
  status                                            Show all environments
  list                                              List registered slots
  logs <slot> [--follow] [--service api|frontend|worker]  View logs
  cleanup [--max-age <hours>]                       Remove stale environments

Environment:
  Agent environments are created at /tmp/neura-agents/<slot>/
  Port registry: /tmp/neura-agents/port-registry.json
  Lockfiles: /tmp/neura-agents/<slot>.lock
EOF
    exit 1
}

main() {
    if [[ $# -lt 1 ]]; then
        usage
    fi

    local command="$1"
    shift

    case "$command" in
        up)
            if [[ $# -lt 1 ]]; then
                log_error "Usage: $0 up <slot> [--branch <branch>] [--force]"
                exit 1
            fi
            local slot="$1"
            shift
            BRANCH="HEAD"
            FORCE="false"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --branch) BRANCH="$2"; shift 2 ;;
                    --force)  FORCE="true"; shift ;;
                    *)        log_error "Unknown option: $1"; exit 1 ;;
                esac
            done
            cmd_up "$slot"
            ;;
        down)
            if [[ $# -lt 1 ]]; then
                log_error "Usage: $0 down <slot> [--drop-db]"
                exit 1
            fi
            local slot="$1"
            shift
            DROP_DB="false"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --drop-db) DROP_DB="true"; shift ;;
                    *)         log_error "Unknown option: $1"; exit 1 ;;
                esac
            done
            cmd_down "$slot"
            ;;
        rebuild)
            if [[ $# -lt 1 ]]; then
                log_error "Usage: $0 rebuild <slot> [--service frontend|backend|all]"
                exit 1
            fi
            local slot="$1"
            shift
            SERVICE="all"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --service) SERVICE="$2"; shift 2 ;;
                    *)         log_error "Unknown option: $1"; exit 1 ;;
                esac
            done
            cmd_rebuild "$slot"
            ;;
        status)
            cmd_status
            ;;
        list)
            cmd_list
            ;;
        logs)
            if [[ $# -lt 1 ]]; then
                log_error "Usage: $0 logs <slot> [--follow] [--service api|frontend|worker]"
                exit 1
            fi
            local slot="$1"
            shift
            FOLLOW="false"
            SERVICE="api"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --follow)  FOLLOW="true"; shift ;;
                    --service) SERVICE="$2"; shift 2 ;;
                    *)         log_error "Unknown option: $1"; exit 1 ;;
                esac
            done
            cmd_logs "$slot"
            ;;
        cleanup)
            MAX_AGE="24"
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --max-age) MAX_AGE="$2"; shift 2 ;;
                    *)         log_error "Unknown option: $1"; exit 1 ;;
                esac
            done
            cmd_cleanup
            ;;
        help|--help|-h)
            usage
            ;;
        *)
            log_error "Unknown command: $command"
            usage
            ;;
    esac
}

main "$@"
