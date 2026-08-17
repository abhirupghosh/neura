#!/usr/bin/env bash
# Build the code-telemetry submodule and install it next to the user's
# existing unit. Auth is the shared Neura API_AUTH_TOKEN — set
# CODE_TELEMETRY_USER_ID (or TELEMETRY_DAEMON_USER_ID on the API) so
# sessions attribute to a real users.id.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/daemons/code-telemetry"
if [[ ! -f "$SRC/go.mod" ]]; then
  echo "missing $SRC — run: git submodule update --init --recursive" >&2
  exit 1
fi

BIN="${CODE_TELEMETRY_BIN:-$HOME/.local/bin/code-telemetry}"
mkdir -p "$(dirname "$BIN")"
(cd "$SRC" && go build -o "$BIN" ./cmd/code-telemetry)
chmod 755 "$BIN"
echo "installed $BIN"
echo "auth: export API_AUTH_TOKEN from Infisical (or CODE_TELEMETRY_API_KEY)"
echo "actor: export CODE_TELEMETRY_USER_ID=<your users.id>  # or set TELEMETRY_DAEMON_USER_ID on the API"
