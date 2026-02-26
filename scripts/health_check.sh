#!/usr/bin/env bash
set -uo pipefail

healthy=true

echo "=== Neura Runners Health Check ==="
echo ""

# --- Check PM2 processes ---

check_pm2_process() {
    local name="$1"
    if pm2 describe "$name" &>/dev/null; then
        status=$(pm2 describe "$name" 2>/dev/null | grep "status" | head -1 | awk '{print $4}')
        if [ "$status" = "online" ]; then
            echo "OK: $name is online"
        else
            echo "FAIL: $name status is '$status'"
            healthy=false
        fi
    else
        echo "FAIL: $name is not registered in PM2"
        healthy=false
    fi
}

check_pm2_process "runners-web"
check_pm2_process "runners-worker"

echo ""

# --- Check health endpoint ---

echo "Checking /health endpoint..."
PORT="${PORT:-7891}"
if response=$(curl -sf --max-time 5 "http://localhost:${PORT}/health" 2>/dev/null); then
    echo "OK: /health returned: $response"
else
    echo "FAIL: /health endpoint not reachable"
    healthy=false
fi

echo ""

# --- Check Redis ---

echo "Checking Redis..."
if redis-cli ping 2>/dev/null | grep -q PONG; then
    echo "OK: Redis is responding"
else
    echo "FAIL: Redis is not responding"
    healthy=false
fi

echo ""

# --- Overall status ---

if [ "$healthy" = true ]; then
    echo "=== HEALTHY ==="
    exit 0
else
    echo "=== UNHEALTHY ==="
    exit 1
fi
