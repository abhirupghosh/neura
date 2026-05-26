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

# gosu lets the entrypoint drop privileges from root -> neura after fixing
# Railway-volume ownership. See scripts/docker-entrypoint.sh.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user — Claude CLI refuses --dangerously-skip-permissions as root
RUN groupadd --gid 1000 neura && useradd --uid 1000 --gid neura --create-home neura \
    && chown -R neura:neura /app /tmp \
    && chmod -R a+rx /app/.venv/bin

# Entrypoint fixes the Railway volume mount root then drops privileges via gosu.
COPY scripts/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Use venv directly — avoids uv run re-sync at startup
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1

# NOTE: no `USER neura` here — the entrypoint runs as root, chowns the
# volume mount, then execs CMD as neura via gosu.
EXPOSE ${PORT:-8080}
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["sh", "-c", "timeout 180 python -m alembic -c src/neura/db/migrations/alembic.ini upgrade head 2>&1 || (echo '[startup] alembic upgrade failed — refusing to start uvicorn so the bad deploy is visible'; exit 1); exec python -m uvicorn neura.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'"]
