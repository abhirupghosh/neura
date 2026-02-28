#!/usr/bin/env bash
set -euo pipefail

API_PORT="${API_PORT:-7891}"
WORKER_PORT="${WORKER_PORT:-8001}"
LOG_DIR="${LOG_DIR:-/tmp/neura/logs}"
WORKTREE_ID="${WORKTREE_ID:-default}"

mkdir -p "$LOG_DIR"

echo "Starting neura-${WORKTREE_ID}-api on port ${API_PORT}..."
echo "Starting neura-${WORKTREE_ID}-worker on port ${WORKER_PORT}..."
echo "Logs: ${LOG_DIR}"

# PM2 start with unique process names
pm2 start ecosystem.config.js \
    --env production \
    --name "neura-${WORKTREE_ID}-api" \
    -- --port "$API_PORT"
