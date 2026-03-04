FROM python:3.11-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-editable
COPY src/ src/
COPY agents/ agents/
COPY mcp_servers/ mcp_servers/
EXPOSE ${PORT:-8080}
CMD ["sh", "-c", "uv run uvicorn neura.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
