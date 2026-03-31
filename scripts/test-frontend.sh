#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRONTEND_DIR="${SCRIPT_DIR}/../frontend"

if [ ! -d "$FRONTEND_DIR" ]; then
    echo "ERROR: frontend/ directory not found at $FRONTEND_DIR"
    exit 1
fi

cd "$FRONTEND_DIR"

echo "=== Installing frontend dependencies ==="
bun install --frozen-lockfile

echo "=== Running lint ==="
bun run lint

echo "=== Running typecheck ==="
bun x tsc --noEmit

echo "=== Frontend tests passed ==="
