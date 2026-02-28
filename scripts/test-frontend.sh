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
npm ci --prefer-offline 2>/dev/null || npm install

echo "=== Running lint ==="
npm run lint

echo "=== Running typecheck ==="
npx tsc --noEmit

echo "=== Frontend tests passed ==="
