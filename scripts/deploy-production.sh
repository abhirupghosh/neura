#!/bin/bash
set -euo pipefail

# Production Deployment Script
#
# Deploys the Neura platform to production. ONLY works from the main branch
# with a clean working tree. This is the sole authorized path to production.
#
# Usage:
#   ./scripts/deploy-production.sh
#
# Prerequisites:
#   - Must be on the 'main' branch
#   - Working tree must be clean (no uncommitted changes)
#   - All tests must pass
#
# AI agents: NEVER run this script. Production deployments are handled by
# humans after PR merge. Use agent-deploy.sh for your agent slot instead.

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

echo "==================================="
echo "  Production Deployment"
echo "==================================="
echo ""

# ---------------------------------------------------------------------------
# 1. Verify we're on main
# ---------------------------------------------------------------------------

CURRENT_BRANCH=$(git branch --show-current)
if [[ "$CURRENT_BRANCH" != "main" ]]; then
    echo "Error: Production deployments must be from 'main' branch." >&2
    echo "  Current branch: $CURRENT_BRANCH" >&2
    echo "" >&2
    echo "  Merge your changes to main first, then run this script." >&2
    exit 1
fi
echo "Branch: main"

# ---------------------------------------------------------------------------
# 2. Verify working tree is clean
# ---------------------------------------------------------------------------

if [[ -n "$(git status --porcelain)" ]]; then
    echo "Error: Working tree has uncommitted changes." >&2
    echo "  Commit or stash changes before deploying." >&2
    exit 1
fi
echo "Working tree: clean"

# ---------------------------------------------------------------------------
# 3. Pull latest
# ---------------------------------------------------------------------------

echo ""
echo "Pulling latest main..."
git pull origin main

# ---------------------------------------------------------------------------
# 4. Install dependencies
# ---------------------------------------------------------------------------

echo ""
echo "Installing backend dependencies..."
uv sync --quiet

if [[ -d "frontend" ]]; then
    echo "Installing frontend dependencies..."
    (cd frontend && bun install --frozen-lockfile)
fi

# ---------------------------------------------------------------------------
# 5. Run lint
# ---------------------------------------------------------------------------

echo ""
echo "Running lint checks..."
uv run ruff check src tests

# ---------------------------------------------------------------------------
# 6. Run tests
# ---------------------------------------------------------------------------

echo ""
echo "Running tests..."
uv run pytest tests/ -x -q --tb=short

# ---------------------------------------------------------------------------
# 7. Build frontend
# ---------------------------------------------------------------------------

if [[ -d "frontend" ]]; then
    echo ""
    echo "Building frontend..."
    (cd frontend && bun run build)
fi

# ---------------------------------------------------------------------------
# 8. Run migrations
# ---------------------------------------------------------------------------

if [[ -f "src/neura/db/migrations/alembic.ini" ]]; then
    echo ""
    echo "Running database migrations..."
    uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head
fi

# ---------------------------------------------------------------------------
# 9. Restart services
# ---------------------------------------------------------------------------

echo ""
echo "Restarting services..."
if [[ -f "ecosystem.config.js" ]]; then
    pm2 restart ecosystem.config.js
else
    # Restart individual services by name
    pm2 restart neura-frontend neura-api neura-worker 2>/dev/null || \
        echo "WARNING: Could not restart PM2 services. Restart them manually."
fi

# ---------------------------------------------------------------------------
# 10. Health check
# ---------------------------------------------------------------------------

echo ""
echo "Waiting for services to start..."
sleep 5

if curl -sf http://127.0.0.1:7892/health > /dev/null 2>&1; then
    echo ""
    echo "==================================="
    echo "  Production deployment complete."
    echo "  Backend:  http://127.0.0.1:7892"
    echo "  Frontend: http://127.0.0.1:7891"
    echo "==================================="
    exit 0
else
    echo ""
    echo "WARNING: Backend health check failed after deploy." >&2
    echo "  Check logs: pm2 logs neura-api" >&2
    exit 1
fi
