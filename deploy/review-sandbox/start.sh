#!/usr/bin/env bash
# Start one process of the neura-review live stack inside the Daytona app
# sandbox (repobox.workspace.yml bindings api, web, worker; LIVE-CONTRACT 1).
#
#   bash deploy/review-sandbox/start.sh api|web|worker
#
# Secrets come from the environment by name (env.template); nothing here prints
# a value. Only the API binds 0.0.0.0 (the sandbox is --public); everything
# else stays on 127.0.0.1 or has no port.
set -euo pipefail
set +x

ROLE="${1:?usage: start.sh api|web|worker}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NEURA_ROOT="$(cd "$HERE/../.." && pwd)"
REVIEW_ROOT="${REVIEW_ROOT:-$NEURA_ROOT/../neura-review}"
cd "$NEURA_ROOT"

require() {
  local missing=()
  for name in "$@"; do
    [ -n "${!name:-}" ] || missing+=("$name")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "[review-sandbox] missing environment: ${missing[*]}" >&2
    exit 64
  fi
}

install_review_package() {
  # neura-review is imported lazily by neura.reviews; the worker and the
  # command parser need it on the same interpreter.
  if ! uv run python -c "import neura_review" >/dev/null 2>&1; then
    uv pip install -q -e "$REVIEW_ROOT"
  fi
}

case "$ROLE" in
  api)
    require DATABASE_URL GITHUB_WEBHOOK_SECRET GITHUB_APP_ID GITHUB_APP_PRIVATE_KEY
    uv sync -q --frozen
    install_review_package
    timeout 300 uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head
    exec uv run uvicorn neura.main:app --host 0.0.0.0 --port 8080 \
      --proxy-headers --forwarded-allow-ips '*'
    ;;
  worker)
    require DATABASE_URL GITHUB_APP_ID GITHUB_APP_PRIVATE_KEY DAYTONA_API_KEY
    uv sync -q --frozen
    install_review_package
    : "${REVIEW_SESSION_DIR:=/var/lib/neura-review/sessions}"
    export REVIEW_SESSION_DIR
    mkdir -p "$REVIEW_SESSION_DIR" && chmod 700 "$REVIEW_SESSION_DIR"
    if [ -n "${CODEX_AUTH_JSON_B64:-}" ]; then
      cred_dir="${XDG_RUNTIME_DIR:-$HOME/.config}/neura-review"
      mkdir -p "$cred_dir" && chmod 700 "$cred_dir"
      umask 077
      printf '%s' "$CODEX_AUTH_JSON_B64" | base64 -d > "$cred_dir/codex-auth.json"
      export REVIEW_CODEX_AUTH_JSON="$cred_dir/codex-auth.json"
      unset CODEX_AUTH_JSON_B64
    fi
    exec uv run python -m neura.reviews.worker
    ;;
  web)
    cd frontend
    if command -v bun >/dev/null 2>&1; then
      bun install --frozen-lockfile >/dev/null
      exec bun run dev -- -H 0.0.0.0 -p 3000
    fi
    npm ci --silent
    exec npm run dev -- -H 0.0.0.0 -p 3000
    ;;
  *)
    echo "unknown role: $ROLE (expected api, web or worker)" >&2
    exit 64
    ;;
esac
