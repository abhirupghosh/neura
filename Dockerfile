# syntax=docker/dockerfile:1
# ---- builder: resolve Python deps, including both private git dependencies ----
# Railway supplies builder ARGs. CI adds ephemeral secret mounts with
# scripts/dockerfile-ci.py because Railway's parser rejects secret mounts.
# Credentials are returned to Git over its helper protocol, never embedded in URLs.
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# GH_TOKEN retains harness access. A separately scoped reviewer token can be provided
# without widening that token's permissions; when set, it must read neura-review,
# codebase-knowledge and review-corpus (scripts/fetch-review-inputs.sh). These ARGs are
# Railway's compatibility path; CI uses ephemeral mounts instead of putting tokens in
# build args.
ARG GH_TOKEN=""
ARG NEURA_REVIEW_REPO_TOKEN=""
COPY --chmod=755 scripts/git-credential-build.sh /usr/local/bin/neura-build-credentials
ENV GIT_TERMINAL_PROMPT=0 \
    GIT_CONFIG_COUNT=3 \
    GIT_CONFIG_KEY_0=credential.helper \
    GIT_CONFIG_VALUE_0="" \
    GIT_CONFIG_KEY_1=credential.helper \
    GIT_CONFIG_VALUE_1=/usr/local/bin/neura-build-credentials \
    GIT_CONFIG_KEY_2=credential.useHttpPath \
    GIT_CONFIG_VALUE_2=true

# Review packer inputs: codebase-knowledge and the review-corpus taxonomy at pinned commits,
# fetched with the same helper credentials. The runtime stage gets them through /app.
COPY --chmod=755 scripts/fetch-review-inputs.sh /usr/local/bin/neura-fetch-review-inputs
RUN neura-fetch-review-inputs /app/review-inputs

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
    && apt-get install -y --no-install-recommends gosu tini ffmpeg git python3 make g++ ca-certificates \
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
# Where the review worker's packer inputs live (scripts/fetch-review-inputs.sh). The taxonomy
# variable is the one neura_review.schema.taxonomy reads, so every consumer finds it.
ENV NEURA_REVIEW_INPUTS=/app/review-inputs \
    NEURA_REVIEW_TAXONOMY=/app/review-inputs/review-corpus/taxonomy/taxonomy.json
# Railway private networking can require IPv6 listeners in older environments.
# Keep the default public-compatible bind, but allow deploys to opt into "::".
ENV UVICORN_HOST=0.0.0.0

# NOTE: no `USER neura` here — the entrypoint runs as root, chowns the
# volume mount, then execs CMD as neura via gosu.
# tini is PID 1: it reaps orphaned children (git's helpers, detached maintenance) and forwards
# SIGTERM. Without it the app is PID 1, never reaps them, and the zombies use up the container's
# process slots until every fork fails (the likely cause of the 2026-11-20 review outage).
EXPOSE ${PORT:-8080}
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["sh", "-c", "if [ \"${NEURA_SKIP_DB_LIFESPAN:-0}\" = \"1\" ] || [ \"${NEURA_SKIP_ALEMBIC:-0}\" = \"1\" ]; then echo '[startup] alembic skipped for this deployment'; else timeout 180 python -m alembic -c src/neura/db/migrations/alembic.ini upgrade head 2>&1 || { echo '[startup] alembic upgrade failed - refusing to start uvicorn so the bad deploy is visible'; exit 1; }; if [ -n \"${TELEMETRY_DATABASE_URL:-}\" ]; then timeout 90 python -m alembic -c alembic_telemetry.ini upgrade head 2>&1 || { echo '[startup] telemetry alembic upgrade failed - refusing to start uvicorn'; exit 1; }; else echo '[startup] telemetry alembic skipped (TELEMETRY_DATABASE_URL unset)'; fi; fi; exec python -m uvicorn neura.main:app --host ${UVICORN_HOST:-0.0.0.0} --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips '*'"]
