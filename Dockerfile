FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app

# Install dependencies first (cached layer)
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-editable --no-install-project

# Copy source and install project
COPY src/ src/
COPY agents/ agents/
COPY mcp_servers/ mcp_servers/
RUN uv sync --no-dev --no-editable

# Create non-root user — Claude CLI refuses --dangerously-skip-permissions as root
RUN groupadd --gid 1000 neura && useradd --uid 1000 --gid neura --create-home neura \
    && chown -R neura:neura /app /tmp \
    && chmod -R a+rx /app/.venv/bin

# Use venv directly — avoids uv run re-sync at startup
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1

USER neura
EXPOSE ${PORT:-8080}
CMD ["sh", "-c", "timeout 15 python -m alembic -c src/neura/db/migrations/alembic.ini upgrade head 2>&1 || true; exec python -m uvicorn neura.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'"]
