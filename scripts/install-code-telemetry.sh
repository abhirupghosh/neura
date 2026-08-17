#!/usr/bin/env bash
# Build the code-telemetry submodule and install it next to the user's
# existing unit. Auth is YOUR Neura personal API token — the same
# bearer you use to query /api/telemetry. Mint at /api/me/api-tokens.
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
echo "auth: put your Neura personal token in ~/.config/code-telemetry/env"
echo "      CODE_TELEMETRY_API_KEY=<same token you use to query /api/telemetry>"
