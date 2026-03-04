FROM python:3.11-slim AS base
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

# Use venv directly — avoids uv run re-sync at startup
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1

EXPOSE ${PORT:-8080}
CMD ["sh", "-c", "alembic -c src/neura/db/migrations/alembic.ini upgrade head && uvicorn neura.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
