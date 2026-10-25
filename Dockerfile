# ---- builder: resolve Python deps, including the private git-hosted axon-harness ----
# axon-harness is a private git dependency; uv shells out to `git` to fetch it, so this
# stage needs both git and a read-scoped token. The token is consumed ONLY in this stage
# (via the GH_TOKEN build arg) and the stage is discarded, so it never appears in the
# deployed image or its `docker history` — unlike a single-stage ARG, which would.
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# GH_TOKEN: read-scoped token for the private harness repo. Railway injects it as a
# build variable (an `ARG` declaration is what picks the service var up); CI passes it
# via `--build-arg`. Empty by default so a fully-cached build can still succeed without it.
ARG GH_TOKEN=""
RUN if [ -n "$GH_TOKEN" ]; then \
        git config --global url."https://x-access-token:${GH_TOKEN}@github.com/".insteadOf "https://github.com/"; \
    fi

# Install dependencies first (cached layer)
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-editable --no-install-project

# Copy source and install project
COPY src/ src/
COPY mcp_servers/ mcp_servers/
COPY alembic_telemetry.ini ./
COPY scripts/ scripts/
RUN uv sync --no-dev --no-editable

# ---- runtime: no GH_TOKEN. git + gitnexus CLI are required for nightly analyze. ----
FROM node:22.23.4-slim AS node
FROM python:3.12-slim AS base
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
WORKDIR /app

# gosu lets the entrypoint drop privileges from root -> neura after fixing
# Railway-volume ownership. See scripts/docker-entrypoint.sh.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu ffmpeg git python3 make g++ ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && npm install -g gitnexus@1.6.10

# Bring over the fully-built app (venv + source) from the builder. The token that
# fetched the private dependency lived only in the builder stage and is absent here.
COPY --from=builder /app /app

# Create non-root user — Claude CLI refuses --dangerously-skip-permissions as root
RUN groupadd --gid 1000 neura && useradd --uid 1000 --gid neura --create-home neura \
    && mkdir -p /var/lib/neura/gitnexus \
    && chown -R neura:neura /app /tmp /var/lib/neura \
    && chmod -R a+rx /app/.venv/bin \
    && chmod +x /app/scripts/git-askpass-github.sh

# Entrypoint fixes the Railway volume mount root then drops privileges via gosu.
COPY scripts/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Use venv directly — avoids uv run re-sync at startup
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
# Railway private networking can require IPv6 listeners in older environments.
# Keep the default public-compatible bind, but allow deploys to opt into "::".
ENV UVICORN_HOST=0.0.0.0

# NOTE: no `USER neura` here — the entrypoint runs as root, chowns the
# volume mount, then execs CMD as neura via gosu.
EXPOSE ${PORT:-8080}
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["sh", "-c", "if [ \"${NEURA_SKIP_DB_LIFESPAN:-0}\" = \"1\" ] || [ \"${NEURA_SKIP_ALEMBIC:-0}\" = \"1\" ]; then echo '[startup] alembic skipped for this deployment'; else timeout 180 python -m alembic -c src/neura/db/migrations/alembic.ini upgrade head 2>&1 || { echo '[startup] alembic upgrade failed - refusing to start uvicorn so the bad deploy is visible'; exit 1; }; if [ -n \"${TELEMETRY_DATABASE_URL:-}\" ]; then timeout 90 python -m alembic -c alembic_telemetry.ini upgrade head 2>&1 || { echo '[startup] telemetry alembic upgrade failed - refusing to start uvicorn'; exit 1; }; else echo '[startup] telemetry alembic skipped (TELEMETRY_DATABASE_URL unset)'; fi; fi; exec python -m uvicorn neura.main:app --host ${UVICORN_HOST:-0.0.0.0} --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'"]
