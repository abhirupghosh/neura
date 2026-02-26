#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "=== Neura Runners Setup ==="
echo "Project root: $PROJECT_ROOT"
echo ""

# --- Check prerequisites ---

check_command() {
    if ! command -v "$1" &>/dev/null; then
        echo "ERROR: $1 is not installed."
        return 1
    fi
}

errors=0

# Python 3.11+
if command -v python3 &>/dev/null; then
    py_version=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
    py_major=$(echo "$py_version" | cut -d. -f1)
    py_minor=$(echo "$py_version" | cut -d. -f2)
    if [ "$py_major" -lt 3 ] || { [ "$py_major" -eq 3 ] && [ "$py_minor" -lt 11 ]; }; then
        echo "ERROR: Python 3.11+ required, found $py_version"
        errors=$((errors + 1))
    else
        echo "OK: Python $py_version"
    fi
else
    echo "ERROR: python3 is not installed."
    errors=$((errors + 1))
fi

# uv
if check_command uv; then
    echo "OK: uv $(uv --version 2>/dev/null || echo '(version unknown)')"
else
    errors=$((errors + 1))
fi

# pm2
if check_command pm2; then
    echo "OK: pm2 $(pm2 --version 2>/dev/null || echo '(version unknown)')"
else
    errors=$((errors + 1))
fi

# redis-cli (implies Redis is installed)
if check_command redis-cli; then
    if redis-cli ping &>/dev/null; then
        echo "OK: Redis is running"
    else
        echo "WARN: redis-cli found but Redis server may not be running"
    fi
else
    errors=$((errors + 1))
fi

if [ "$errors" -gt 0 ]; then
    echo ""
    echo "ERROR: $errors prerequisite(s) missing. Install them before continuing."
    exit 1
fi

echo ""

# --- Install dependencies ---

echo "Installing Python dependencies..."
cd "$PROJECT_ROOT"
uv sync --extra dev
echo "Dependencies installed."
echo ""

# --- Create directories ---

mkdir -p "$PROJECT_ROOT/logs"
mkdir -p "$PROJECT_ROOT/tmp"
echo "Created logs/ and tmp/ directories."

# --- Copy .env ---

if [ ! -f "$PROJECT_ROOT/.env" ]; then
    if [ -f "$PROJECT_ROOT/.env.example" ]; then
        cp "$PROJECT_ROOT/.env.example" "$PROJECT_ROOT/.env"
        echo "Copied .env.example to .env"
    else
        echo "WARN: No .env.example found, skipping .env creation"
    fi
else
    echo ".env already exists, skipping copy."
fi

echo ""
echo "=== Setup Complete ==="
echo ""
echo "Next steps:"
echo "  1. Edit .env with your actual configuration values"
echo "  2. Ensure Redis is running: redis-cli ping"
echo "  3. Start services: pm2 start ecosystem.config.js"
echo "  4. Check status: pm2 status"
echo "  5. View logs: pm2 logs"
