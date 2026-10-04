#!/usr/bin/env bash
set -uo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${NEURA_ENV_FILE:-$PROJECT_ROOT/.env.local}"
GIT_COMMON_DIR="$(git -C "$PROJECT_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
ROOT_REPO_DIR=""
if [[ -n "$GIT_COMMON_DIR" ]]; then
    if [[ "$GIT_COMMON_DIR" != /* ]]; then
        GIT_COMMON_DIR="$PROJECT_ROOT/$GIT_COMMON_DIR"
    fi
    ROOT_REPO_DIR="$(cd "$(dirname "$GIT_COMMON_DIR")" 2>/dev/null && pwd || true)"
fi
SANDBOX_REPO="${NEURA_E2E_SANDBOX_REPO:-abhirupghosh/neura-e2e-sandbox}"
ORCHESTRATOR_CHANNEL="${NEURA_ORCHESTRATOR_SLACK_CHANNEL:-neura-orchestrator}"
SANDBOX_CHANNEL="${NEURA_SANDBOX_SLACK_CHANNEL:-neura-orchestrator}"

errors=0
warnings=0

log() {
    printf '%s\n' "$*"
}

ok() {
    log "[ok] $*"
}

warn() {
    warnings=$((warnings + 1))
    log "[warn] $*"
}

fail() {
    errors=$((errors + 1))
    log "[missing] $*"
}

section() {
    log ""
    log "== $* =="
}

trim_value() {
    local value="$1"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    if [[ "$value" == \"*\" && "$value" == *\" ]]; then
        value="${value:1:${#value}-2}"
    elif [[ "$value" == \'*\' && "$value" == *\' ]]; then
        value="${value:1:${#value}-2}"
    fi
    printf '%s' "$value"
}

env_file_value() {
    local key="$1"
    local file="${2:-$ENV_FILE}"
    [[ -f "$file" ]] || return 1

    awk -v wanted="$key" '
        function trim(s) {
            sub(/^[ \t\r\n]+/, "", s)
            sub(/[ \t\r\n]+$/, "", s)
            return s
        }
        /^[ \t]*(#|$)/ { next }
        {
            line = $0
            sub(/^[ \t]*export[ \t]+/, "", line)
            eq = index(line, "=")
            if (eq == 0) { next }
            key = trim(substr(line, 1, eq - 1))
            if (key == wanted) {
                value = trim(substr(line, eq + 1))
                print value
                found = 1
            }
        }
        END { if (!found) { exit 1 } }
    ' "$file" | tail -n 1
}

config_value() {
    local key="$1"
    local file value

    value="$(printenv "$key" 2>/dev/null || true)"
    if [[ -n "$value" ]]; then
        printf '%s' "$value"
        return 0
    fi

    local config_files=(
        "$ENV_FILE"
        "$PROJECT_ROOT/.env"
        "$ROOT_REPO_DIR/.env.local"
        "$ROOT_REPO_DIR/.env"
    )
    for file in "${config_files[@]}"; do
        [[ -n "$file" ]] || continue
        value="$(env_file_value "$key" "$file" 2>/dev/null || true)"
        if [[ -n "$value" ]]; then
            trim_value "$value"
            return 0
        fi
    done

    return 1
}

is_usable_value() {
    local value="$1"
    local lower
    lower="$(printf '%s' "$value" | tr '[:upper:]' '[:lower:]')"

    case "$lower" in
        "" | "\"\"" | "''" | "todo" | "tbd" | "changeme" | "change-me" | \
            "change_me" | "placeholder" | "your-"* | *"your_"* | *"replace_me"* | \
            *"replace-me"* | "dev-secret-for-testing")
            return 1
            ;;
    esac

    return 0
}

config_is_set() {
    local key="$1"
    local value
    value="$(config_value "$key" 2>/dev/null || true)"
    [[ -n "$value" ]] && is_usable_value "$value"
}

check_required_key() {
    local key="$1"
    if config_is_set "$key"; then
        ok "$key configured"
    else
        fail "$key is missing or placeholder in environment or configured env files"
    fi
}

check_manual_marker() {
    local key="$1"
    local description="$2"
    local value

    value="$(config_value "$key" 2>/dev/null || true)"
    case "$(printf '%s' "$value" | tr '[:upper:]' '[:lower:]')" in
        "1" | "true" | "yes")
            ok "$description confirmed ($key)"
            ;;
        *)
            fail "$description not confirmed; set $key=true after verifying it"
            ;;
    esac
}

check_command() {
    local command_name="$1"
    local install_hint="$2"

    if command -v "$command_name" >/dev/null 2>&1; then
        ok "$command_name available"
        return 0
    fi

    fail "$command_name not found. $install_hint"
    return 1
}

version_ge_major() {
    local actual_major="$1"
    local required_major="$2"
    [[ "$actual_major" =~ ^[0-9]+$ ]] && [[ "$actual_major" -ge "$required_major" ]]
}

check_node() {
    local major version

    if ! command -v node >/dev/null 2>&1; then
        fail "node not found. Install Node.js 20+."
        return
    fi

    version="$(node -p 'process.versions.node' 2>/dev/null || true)"
    major="$(printf '%s' "$version" | cut -d. -f1)"
    if version_ge_major "$major" 20; then
        ok "node $version available"
    else
        fail "node 20+ required; found ${version:-unknown}"
    fi
}

check_docker_running() {
    if ! command -v docker >/dev/null 2>&1; then
        fail "docker not found. Install Docker and start it."
        return 1
    fi

    if docker info >/dev/null 2>&1; then
        ok "docker daemon responding"
        return 0
    fi

    fail "docker daemon is not responding. Start Docker before running the loop."
    return 1
}

check_playwright_chromium() {
    local node_check

    if [[ ! -d "$PROJECT_ROOT/frontend/node_modules" ]]; then
        fail "frontend dependencies are missing. Run 'cd frontend && bun install'."
        return
    fi

    node_check='const fs=require("fs"); const { chromium } = require("playwright"); process.exit(fs.existsSync(chromium.executablePath()) ? 0 : 1);'
    if (cd "$PROJECT_ROOT/frontend" && node -e "$node_check" >/dev/null 2>&1); then
        ok "Playwright Chromium installed"
    else
        fail "Playwright Chromium missing. Run 'cd frontend && bun run e2e:install'."
    fi
}

check_gh() {
    if ! command -v gh >/dev/null 2>&1; then
        fail "gh CLI not found. Install GitHub CLI and authenticate."
        return 1
    fi

    if gh auth status >/dev/null 2>&1; then
        ok "gh CLI authenticated"
        return 0
    fi

    fail "gh CLI is not authenticated. Run 'gh auth login' with repo and workflow scopes."
    return 1
}

check_gh_stack() {
    if ! command -v gh >/dev/null 2>&1; then
        fail "gh-stack cannot be checked because gh is missing"
        return
    fi

    if gh extension list 2>/dev/null | awk '{print $1}' | grep -Eq '(^|/)gh-stack$'; then
        ok "gh-stack extension installed"
    elif gh stack --help >/dev/null 2>&1; then
        ok "gh-stack extension installed"
    else
        fail "gh-stack extension missing. Install the repo's gh-stack extension before PR stacking."
    fi
}

check_sandbox_repo() {
    local can_push

    if ! gh auth status >/dev/null 2>&1; then
        warn "skipping sandbox repo check because gh is not authenticated"
        return
    fi

    if ! gh api "repos/$SANDBOX_REPO" >/dev/null 2>&1; then
        fail "$SANDBOX_REPO is not visible to the authenticated gh user"
        return
    fi

    ok "$SANDBOX_REPO exists and is visible"
    can_push="$(gh api "repos/$SANDBOX_REPO" --jq '.permissions.push // false' 2>/dev/null || true)"
    if [[ "$can_push" == "true" ]]; then
        ok "authenticated gh user has push rights to $SANDBOX_REPO"
    else
        fail "authenticated gh user lacks push rights to $SANDBOX_REPO; PR Companion E2E needs bot push/PR-create rights"
    fi
}

check_railway() {
    if ! command -v railway >/dev/null 2>&1; then
        fail "railway CLI not found. Install Railway CLI and authenticate to Neura."
        return
    fi

    if railway whoami >/dev/null 2>&1; then
        ok "railway CLI authenticated"
    else
        fail "railway CLI is not authenticated. Run 'railway login'."
        return
    fi

    if railway status >/dev/null 2>&1; then
        ok "railway project/environment linked"
    else
        fail "railway workspace is not linked here. Run 'railway link' for the Neura production project."
    fi
}

redis_url() {
    local value
    value="$(config_value REDIS_URL 2>/dev/null || true)"
    if [[ -n "$value" ]]; then
        printf '%s' "$value"
    else
        printf '%s' "redis://localhost:6379"
    fi
}

check_redis() {
    local url

    if ! command -v redis-cli >/dev/null 2>&1; then
        fail "redis-cli not found. Install Redis CLI and make Redis reachable."
        return
    fi

    url="$(redis_url)"
    if redis-cli -u "$url" ping 2>/dev/null | grep -q '^PONG$'; then
        ok "Redis responding"
    else
        fail "Redis is not responding. Start Redis locally or set REDIS_URL to a reachable instance."
    fi
}

postgres_url() {
    local value key

    for key in POSTGRES_URL DATABASE_URL; do
        value="$(config_value "$key" 2>/dev/null || true)"
        if [[ "$value" == postgres://* || "$value" == postgresql://* ]]; then
            printf '%s' "$value"
            return 0
        fi
    done

    # Local Conductor workspaces may already have a shared pgvector container
    # instead of a repo-local compose service. Detect the known dev container so
    # the prerequisite gate verifies the real local Postgres path without
    # requiring every worktree to duplicate POSTGRES_URL.
    if command -v docker >/dev/null 2>&1; then
        local host_port
        host_port="$(docker port neura-postgres 5432/tcp 2>/dev/null | sed -n 's/.*:\([0-9][0-9]*\)$/\1/p' | head -n 1)"
        if [[ -n "$host_port" ]]; then
            printf 'postgresql://postgres:postgres@localhost:%s/postgres' "$host_port"
            return 0
        fi
    fi

    return 1
}

postgres_env_args() {
    local host port user database password

    host="$(config_value POSTGRES_HOST 2>/dev/null || true)"
    port="$(config_value POSTGRES_PORT 2>/dev/null || true)"
    user="$(config_value POSTGRES_USER 2>/dev/null || true)"
    database="$(config_value POSTGRES_DB 2>/dev/null || true)"
    password="$(config_value POSTGRES_PASSWORD 2>/dev/null || true)"

    export PGHOST="${host:-localhost}"
    export PGPORT="${port:-5432}"
    export PGUSER="${user:-neura}"
    export PGDATABASE="${database:-neura}"
    export PGPASSWORD="$password"
}

run_psql_scalar() {
    local sql="$1"
    local url

    if url="$(postgres_url 2>/dev/null)"; then
        PGCONNECT_TIMEOUT="${PGCONNECT_TIMEOUT:-5}" psql "$url" -XAtq -v ON_ERROR_STOP=1 -c "$sql"
    else
        postgres_env_args
        PGCONNECT_TIMEOUT="${PGCONNECT_TIMEOUT:-5}" psql -XAtq -v ON_ERROR_STOP=1 -c "$sql"
    fi
}

check_postgres_pgvector() {
    local server_version vector_available vector_installed

    if ! command -v psql >/dev/null 2>&1; then
        fail "psql not found. Install PostgreSQL client tools."
        return
    fi

    server_version="$(run_psql_scalar "SHOW server_version_num;" 2>/dev/null || true)"
    if [[ -z "$server_version" ]]; then
        fail "Postgres is not reachable. Start local Postgres/pgvector or configure POSTGRES_URL/DATABASE_URL."
        return
    fi

    if [[ "$server_version" =~ ^[0-9]+$ && "$server_version" -ge 160000 ]]; then
        ok "Postgres 16+ reachable"
    else
        fail "Postgres 16+ required; reachable server is version_num=${server_version:-unknown}"
    fi

    vector_available="$(run_psql_scalar "SELECT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector');" 2>/dev/null || true)"
    if [[ "$vector_available" == "t" ]]; then
        ok "pgvector extension available"
    else
        fail "pgvector extension is not available on the reachable Postgres server"
    fi

    vector_installed="$(run_psql_scalar "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector');" 2>/dev/null || true)"
    if [[ "$vector_installed" == "t" ]]; then
        ok "pgvector extension installed in target database"
    else
        fail "pgvector extension is available but not installed. Run 'CREATE EXTENSION IF NOT EXISTS vector;' on the target database."
    fi
}

curl_with_bearer() {
    local token="$1"
    local url="$2"

    curl --silent --show-error --max-time 10 --config - "$url" <<CURL
header = "Authorization: Bearer ${token}"
CURL
}

json_bool_ok() {
    python3 -c 'import json,sys; data=json.load(sys.stdin); sys.exit(0 if data.get("ok") is True else 1)' 2>/dev/null
}

slack_channel_status() {
    local channel="$1"
    python3 -c '
import json
import sys

wanted = sys.argv[1].lstrip("#")
data = json.load(sys.stdin)
if data.get("ok") is not True:
    sys.exit(4)

for channel in data.get("channels", []):
    if channel.get("name") == wanted or channel.get("id") == wanted:
        sys.exit(0 if channel.get("is_member") else 2)

sys.exit(3)
' "$channel"
}

check_slack_api_scope() {
    local token="$1"
    local url="$2"
    local description="$3"
    local scope_hint="$4"
    local response

    response="$(curl_with_bearer "$token" "$url" 2>/dev/null || true)"
    if printf '%s' "$response" | json_bool_ok; then
        ok "$description verified"
    else
        fail "$description failed; verify Slack bot scope $scope_hint is granted in the Neura workspace"
    fi
}

check_slack() {
    local token auth_response list_response channel status orchestrator_channel sandbox_channel

    token="$(config_value SLACK_BOT_TOKEN 2>/dev/null || true)"
    if [[ -z "$token" ]] || ! is_usable_value "$token"; then
        fail "SLACK_BOT_TOKEN missing; cannot verify Slack bot readiness"
        return
    fi

    if ! command -v curl >/dev/null 2>&1; then
        fail "curl not found; cannot verify Slack bot readiness"
        return
    fi

    if ! command -v python3 >/dev/null 2>&1; then
        fail "python3 not found; cannot parse Slack API responses"
        return
    fi

    auth_response="$(curl_with_bearer "$token" "https://slack.com/api/auth.test" 2>/dev/null || true)"
    if printf '%s' "$auth_response" | json_bool_ok; then
        ok "Slack bot token authenticated"
    else
        fail "Slack bot token failed auth.test; rotate or reinstall the bot token"
        return
    fi

    check_slack_api_scope \
        "$token" "https://slack.com/api/users.list?limit=1" \
        "Slack users.read" "users:read"
    check_slack_api_scope \
        "$token" "https://slack.com/api/conversations.list?types=public_channel&limit=1" \
        "Slack public-channel visibility" "channels:read"
    check_slack_api_scope \
        "$token" "https://slack.com/api/conversations.list?types=private_channel&limit=1" \
        "Slack private-channel visibility" "groups:read"
    check_slack_api_scope \
        "$token" "https://slack.com/api/conversations.list?types=im&limit=1" \
        "Slack DM visibility" "im:read"
    check_slack_api_scope \
        "$token" "https://slack.com/api/conversations.list?types=mpim&limit=1" \
        "Slack multi-person DM visibility" "mpim:read"

    orchestrator_channel="$(config_value NEURA_ORCHESTRATOR_SLACK_CHANNEL 2>/dev/null || true)"
    sandbox_channel="$(config_value NEURA_SANDBOX_SLACK_CHANNEL 2>/dev/null || true)"
    orchestrator_channel="${orchestrator_channel:-$ORCHESTRATOR_CHANNEL}"
    sandbox_channel="${sandbox_channel:-$SANDBOX_CHANNEL}"

    list_response="$(curl_with_bearer "$token" "https://slack.com/api/conversations.list?types=public_channel,private_channel&limit=1000" 2>/dev/null || true)"
    for channel in "$orchestrator_channel" "$sandbox_channel"; do
        if [[ "$channel" == "null" || "$channel" == "none" || -z "$channel" ]]; then
            warn "Slack channel check disabled for one configured channel"
            continue
        fi

        status=0
        printf '%s' "$list_response" | slack_channel_status "$channel" >/dev/null 2>&1 || status=$?
        case "$status" in
            0)
                ok "Slack bot is a member of #${channel#\#}"
                ;;
            2)
                fail "Slack channel #${channel#\#} exists, but the bot is not a member. Invite the bot before enabling loop alerts."
                ;;
            3)
                fail "Slack channel #${channel#\#} was not visible to the bot. Create it or grant channel visibility."
                ;;
            *)
                fail "Slack conversations.list failed; verify bot scopes include channels:read/groups:read and the token is installed in the Neura workspace"
                ;;
        esac
    done
}

main() {
    log "Neura Phase 0 prerequisite check"
    log "Project root: $PROJECT_ROOT"

    section ".env.local"
    if [[ -f "$ENV_FILE" ]]; then
        ok ".env.local present"
    else
        fail ".env.local missing at $ENV_FILE"
    fi
    if [[ -n "$ROOT_REPO_DIR" && "$ROOT_REPO_DIR" != "$PROJECT_ROOT" && -f "$ROOT_REPO_DIR/.env" ]]; then
        ok "root repo .env present"
    fi

    section "Required keys"
    local required_keys=(
        AI_GATEWAY_API_KEY
        OPENAI_API_KEY
        GITHUB_WEBHOOK_SECRET
        SLACK_BOT_TOKEN
        SLACK_SIGNING_SECRET
        GREPTILE_API_KEY
        LINEAR_API_KEY
        RAILWAY_API_TOKEN
        API_AUTH_TOKEN
        FIGMA_ACCESS_TOKEN
    )
    local key
    for key in "${required_keys[@]}"; do
        check_required_key "$key"
    done
    if config_is_set ANTHROPIC_API_KEY; then
        ok "ANTHROPIC_API_KEY configured (optional; Codex runtime does not require it)"
    else
        warn "ANTHROPIC_API_KEY not configured; optional because the orchestrator uses Codex CLI on the user's subscription"
    fi

    section "Manual connector confirmations"
    check_manual_marker NEURA_MS_GRAPH_ADMIN_CONSENT_CONFIRMED "Microsoft Graph admin consent"
    check_manual_marker NEURA_LINEAR_WORKSPACE_ADMIN_CONFIRMED "Linear workspace-admin access"
    check_manual_marker NEURA_NOTION_WORKSPACE_INSTALL_CONFIRMED "Notion workspace install"
    check_manual_marker NEURA_GITHUB_APP_INSTALL_CONFIRMED "GitHub App install across Neura repos"
    check_manual_marker NEURA_FIGMA_TEAM_ACCESS_CONFIRMED "Figma team-level access"
    check_manual_marker NEURA_BETTER_AUTH_TEST_USER_CREATION_CONFIRMED "Better Auth ephemeral E2E user creation"
    check_manual_marker NEURA_BETTER_AUTH_AGENT_ADMIN_CONFIRMED "agent@abhirupghosh.com Better Auth admin account"

    section "Local toolchain"
    check_command python3 "Install Python 3.11+."
    check_command uv "Install uv."
    check_command bun "Install Bun."
    check_node
    check_command ffmpeg "Install ffmpeg for E2E video conversion."
    check_command curl "Install curl."
    check_docker_running
    check_playwright_chromium

    section "GitHub"
    check_gh
    check_gh_stack
    check_sandbox_repo

    section "Railway"
    check_railway

    section "Postgres + pgvector"
    check_postgres_pgvector

    section "Redis"
    check_redis

    section "Slack"
    check_slack

    log ""
    if [[ "$errors" -gt 0 ]]; then
        log "FAILED: $errors missing prerequisite(s), $warnings warning(s)."
        log "No secret values were printed. Fix the missing items above, then rerun scripts/check-prerequisites.sh."
        exit 1
    fi

    log "PASSED: all prerequisites satisfied ($warnings warning(s))."
}

main "$@"
