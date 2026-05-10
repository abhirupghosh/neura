#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${NEURA_ENV_FILE:-$PROJECT_ROOT/.env.local}"
STATE="${NEURA_SLACK_OAUTH_STATE:-neura-reconsent-$(date +%Y%m%d%H%M%S)}"
MODE="${1:-url}"
CODE="${2:-}"

BOT_SCOPES="channels:read,chat:write,groups:read,im:history,im:read,im:write,mpim:read,reactions:write,users:read,users:read.email"

env_value() {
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
                if (value ~ /^".*"$/ || value ~ /^'\''.*'\''$/) {
                    value = substr(value, 2, length(value) - 2)
                }
                print value
                found = 1
            }
        }
        END { if (!found) { exit 1 } }
    ' "$file" | tail -n 1
}

config_value() {
    local key="$1"
    local value

    value="${!key:-}"
    if [[ -n "$value" ]]; then
        printf '%s' "$value"
        return 0
    fi

    for file in "$ENV_FILE" "$PROJECT_ROOT/.env"; do
        value="$(env_value "$key" "$file" 2>/dev/null || true)"
        if [[ -n "$value" ]]; then
            printf '%s' "$value"
            return 0
        fi
    done

    return 1
}

extract_oauth_code() {
    local raw="$1"
    RAW_OAUTH_CODE="$raw" python3 - <<'PY'
import os
import sys
from urllib.parse import parse_qs, urlparse

raw = os.environ["RAW_OAUTH_CODE"].strip()
code = ""

if "://" in raw:
    parsed = urlparse(raw)
    code = parse_qs(parsed.query).get("code", [""])[0]
elif raw.startswith("?") or raw.startswith("code=") or "&code=" in raw:
    code = parse_qs(raw.removeprefix("?")).get("code", [""])[0]
else:
    code = raw

if not code:
    print("Could not find OAuth code in input", file=sys.stderr)
    sys.exit(1)

print(code)
PY
}

client_id="$(config_value SLACK_OAUTH_CLIENT_ID 2>/dev/null || true)"
client_secret="$(config_value SLACK_OAUTH_CLIENT_SECRET 2>/dev/null || true)"
redirect_uri="$(config_value SLACK_OAUTH_REDIRECT_URI 2>/dev/null || true)"

if [[ -z "$client_id" ]]; then
    printf 'SLACK_OAUTH_CLIENT_ID is required in environment or %s\n' "$ENV_FILE" >&2
    exit 1
fi

if [[ -z "$redirect_uri" ]]; then
    printf 'SLACK_OAUTH_REDIRECT_URI is required in environment or %s\n' "$ENV_FILE" >&2
    exit 1
fi

case "$MODE" in
    --check)
        printf 'Slack re-consent URL inputs present. Required bot scopes: %s\n' "$BOT_SCOPES"
        ;;
    --extract-code)
        if [[ -z "$CODE" ]]; then
            printf 'Usage: %s --extract-code <oauth-code-or-callback-url>\n' "$0" >&2
            exit 2
        fi
        extract_oauth_code "$CODE"
        ;;
    --exchange-code)
        if [[ -z "$CODE" ]]; then
            printf 'Usage: %s --exchange-code <oauth-code-or-callback-url>\n' "$0" >&2
            exit 2
        fi
        if [[ -z "$client_secret" ]]; then
            printf 'SLACK_OAUTH_CLIENT_SECRET is required in environment or %s\n' "$ENV_FILE" >&2
            exit 1
        fi
        CODE="$(extract_oauth_code "$CODE")"

        response="$(
            curl -sS -X POST "https://slack.com/api/oauth.v2.access" \
                --data-urlencode "client_id=$client_id" \
                --data-urlencode "client_secret=$client_secret" \
                --data-urlencode "code=$CODE" \
                --data-urlencode "redirect_uri=$redirect_uri"
        )"

        RESPONSE="$response" TARGET_ENV_FILE="$ENV_FILE" REQUIRED_SCOPE="mpim:read" python3 - <<'PY'
import json
import os
import pathlib
import shutil
import sys
import time

try:
    data = json.loads(os.environ["RESPONSE"])
except json.JSONDecodeError:
    print("Slack OAuth token exchange returned non-JSON output", file=sys.stderr)
    sys.exit(1)

if data.get("ok") is not True:
    error = data.get("error", "unknown_error")
    print(f"Slack OAuth token exchange failed: {error}", file=sys.stderr)
    sys.exit(1)

token = data.get("access_token", "")
if not token:
    print("Slack OAuth token exchange did not return a bot token", file=sys.stderr)
    sys.exit(1)

scopes = [scope.strip() for scope in data.get("scope", "").split(",") if scope.strip()]
required_scope = os.environ["REQUIRED_SCOPE"]
if required_scope not in scopes:
    granted = ",".join(scopes) or "<none>"
    print(
        f"Slack OAuth token exchange succeeded, but {required_scope} is not in granted bot scopes: {granted}",
        file=sys.stderr,
    )
    sys.exit(1)

env_file = pathlib.Path(os.environ["TARGET_ENV_FILE"])
env_file.parent.mkdir(parents=True, exist_ok=True)
if env_file.exists():
    backup = env_file.with_name(f"{env_file.name}.bak.{time.strftime('%Y%m%d%H%M%S')}")
    shutil.copy2(env_file, backup)
    lines = env_file.read_text().splitlines()
else:
    backup = None
    lines = []

updated = False
next_lines: list[str] = []
for line in lines:
    stripped = line.lstrip()
    if stripped.startswith("SLACK_BOT_TOKEN=") or stripped.startswith("export SLACK_BOT_TOKEN="):
        prefix = "export SLACK_BOT_TOKEN=" if stripped.startswith("export ") else "SLACK_BOT_TOKEN="
        indent = line[: len(line) - len(stripped)]
        next_lines.append(f"{indent}{prefix}{token}")
        updated = True
    else:
        next_lines.append(line)

if not updated:
    if next_lines and next_lines[-1].strip():
        next_lines.append("")
    next_lines.append(f"SLACK_BOT_TOKEN={token}")

env_file.write_text("\n".join(next_lines) + "\n")

print(f"Updated {env_file} with refreshed SLACK_BOT_TOKEN (length {len(token)}).")
if backup:
    print(f"Backup written to {backup}.")
print(f"Granted bot scopes: {','.join(scopes)}")
PY
        ;;
    url|"")
        CLIENT_ID="$client_id" REDIRECT_URI="$redirect_uri" BOT_SCOPES="$BOT_SCOPES" STATE="$STATE" python3 - <<'PY'
import os
from urllib.parse import urlencode

params = {
    "client_id": os.environ["CLIENT_ID"],
    "redirect_uri": os.environ["REDIRECT_URI"],
    "scope": os.environ["BOT_SCOPES"],
    "state": os.environ["STATE"],
}
print("https://slack.com/oauth/v2/authorize?" + urlencode(params))
PY
        ;;
    *)
        printf 'Usage: %s [--check|--extract-code <oauth-code-or-callback-url>|--exchange-code <oauth-code-or-callback-url>]\n' "$0" >&2
        exit 2
        ;;
esac
