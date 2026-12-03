# Neura

Neura is a self-hostable, multi-source agent platform. It connects engineering tools (GitHub, Slack, Notion, and external MCP servers) to LLM-backed agents, hosts shared MCP servers for coding agents, and ingests coding-session transcripts for analytics.

## Why Neura

Engineering context is usually split across pull requests, Slack threads, Notion pages, local coding sessions, and review notes. Neura brings those sources into one Postgres-backed API and web dashboard so teams and coding agents can share memory, evidence, documents, to-dos, and session telemetry on infrastructure they control. All LLM calls route through the Vercel AI Gateway with zero data retention enabled (`src/neura/llm/gateway.py`).

## Components

- **API and background worker** ([`src/neura/`](src/neura/)): FastAPI backend (`neura.main:app`) with GitHub and Slack webhooks, event-driven flows (`src/neura/flows/`), LLM chat agents (`src/neura/llm/`), Postgres persistence via `asyncpg` and Alembic migrations, and a Redis-backed `arq` worker (`python -m neura.queue.run_worker`).
- **Hosted MCP servers** (Streamable HTTP with bearer auth, mounted on the FastAPI app):
  - `/mcp/agent-workbench` (`src/neura/workbench/`): evidence uploads (S3/R2), shared learnings/memory, and task coordination.
  - `/mcp/todo` (`src/neura/todo/`): owner-scoped to-do management.
  - `/mcp/docs` (`src/neura/documents/`): project-scoped Markdown and HTML document hosting with shareable links.
  - `/mcp/reviews` (`src/neura/reviews_mcp/`): PR review reads and finding actions for coding agents (personal API tokens).
- **Dashboard and auth** ([`frontend/`](frontend/), [`auth-server/`](auth-server/)): Next.js dashboard (chat, projects, repositories, tasks, to-dos, library/documents, transcripts, productivity analytics, reviews, and settings) paired with a standalone Bun Better Auth service.
- **Public document share service** (`src/neura/share/app.py`, [`Dockerfile.share`](Dockerfile.share)): optional, origin-isolated FastAPI service that serves `public` documents as sanitized HTML.
- **Session telemetry** (`src/neura/telemetry/`, `daemons/code-telemetry`): ingests coding-agent transcripts (such as Claude Code and Codex) shipped by the [code-telemetry](https://github.com/abhirupghosh/code-telemetry) Go daemon (git submodule at `daemons/code-telemetry`) into an optional TimescaleDB analytics database (`TELEMETRY_DATABASE_URL`).
- **CLI** (`neura`, defined in [`pyproject.toml`](pyproject.toml)): subcommands for `docs`, `eval`, `codex`, `sessions`, `mesh`, `workbench`, and `mcp`.
- **Consumed MCP servers** ([`mcp_servers/`](mcp_servers/)): YAML definitions with `${VAR}` interpolation for external MCP servers (such as GitHub, Sentry, Greptile, and Codex).

### Optional PR-review engine

Live automated PR review execution (`src/neura/reviews/`, `src/neura/reviews_mcp/`) depends on the separately distributed private `neura_review` package, which is absent from the public build. Without it, review dispatch stays off (`REVIEW_DISPATCHER=noop` and empty repo allowlists) and dependent review tests skip automatically.

## Getting started

### Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Docker (for local Postgres with `pgvector` and Redis via [`docker-compose.yml`](docker-compose.yml))
- [Bun](https://bun.sh/) 1.4+ and Node.js 22 (for `frontend/` and `auth-server/`)
- Go 1.25+ (only if building or testing the `daemons/code-telemetry` submodule)

### Install

```bash
git clone --recurse-submodules https://github.com/abhirupghosh/neura.git
cd neura
uv sync --extra dev

# Optional: install JS dependencies for the dashboard and auth server
(cd frontend && bun install)
(cd auth-server && bun install)
```

If you cloned without `--recurse-submodules`, initialize the telemetry daemon submodule with:

```bash
git submodule update --init --recursive
```

### Configure

Copy [`.env.example`](.env.example) to `.env` (git-ignored) and set the values you need:

```bash
cp .env.example .env
```

Key environment variables:

- `GITHUB_WEBHOOK_SECRET`: required at startup and test import time (has no default in [`src/neura/config.py`](src/neura/config.py); use any non-empty placeholder locally).
- `DATABASE_URL` (or `POSTGRES_*`): Postgres connection URL (`postgresql+asyncpg://...`). The bundled [`docker-compose.yml`](docker-compose.yml) exposes Postgres on host port `5433` (`DOCKER_POSTGRES_PORT`) and Redis on host port `6380` (`DOCKER_REDIS_PORT`).
- `REDIS_URL`: Redis URL for queues and rate limits (defaults to `redis://localhost:6379`; point to port `6380` if using the Compose Redis container from the host).
- `AI_GATEWAY_API_KEY`: Vercel AI Gateway key for LLM completions.
- `NEURA_BOOTSTRAP_ADMIN_EMAIL` and `NEURA_BOOTSTRAP_ADMIN_PASSWORD`: optional pair used by migration `005` (or [`scripts/seed_users.py`](scripts/seed_users.py)) to create the initial admin user. There are no default credentials.
- `BETTER_AUTH_SECRET`: signing secret required by `auth-server/`.

Optional integrations (GitHub App, Slack, Notion, S3/R2 storage, Langfuse, Sentry, and `TELEMETRY_DATABASE_URL`) remain disabled until configured.

### Run locally

Start backing services, apply migrations, and start the backend:

```bash
docker compose up -d postgres redis

# Export .env so Alembic and local processes read the same environment
set -a && source .env && set +a

# Apply main database migrations (creates bootstrap admin if NEURA_BOOTSTRAP_ADMIN_* are set)
uv run alembic upgrade head

# Optional: apply telemetry migrations only when TELEMETRY_DATABASE_URL is set
uv run alembic -c alembic_telemetry.ini upgrade head

# Start the FastAPI backend (port 7892)
uv run uvicorn neura.main:app --host 127.0.0.1 --port 7892
```

In separate terminals, start the optional background worker, auth server, and dashboard:

```bash
# Background arq worker
uv run python -m neura.queue.run_worker

# Auth server (port 4000; requires DATABASE_URL and BETTER_AUTH_SECRET)
cd auth-server && bun run dev

# Next.js dashboard (port 7891)
cd frontend && BACKEND_URL=http://127.0.0.1:7892 AUTH_SERVER_URL=http://127.0.0.1:4000 bun run dev --hostname 127.0.0.1 --port 7891
```

Production container images are built from [`Dockerfile`](Dockerfile) (API and worker) and [`Dockerfile.share`](Dockerfile.share) (public document share service):

```bash
docker build -t neura-api .
```

### Test and check

These commands mirror [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

```bash
# Python lint and formatting
uv run ruff check src tests
uv run ruff format --check src tests

# Backend tests (tests requiring Postgres or Redis skip when not configured)
GITHUB_WEBHOOK_SECRET=<any-value> uv run pytest

# Docs frontmatter and link validation
GITHUB_WEBHOOK_SECRET=<any-value> uv run neura docs check --format json

# Frontend typecheck, lint, and unit tests
cd frontend && bunx tsc --noEmit -p . && bun run lint && bun run test:ci

# Auth server typecheck and unit tests
cd auth-server && bunx tsc --noEmit -p . && bun test

# Telemetry daemon submodule tests
cd daemons/code-telemetry && go test ./... -count=1
```

## Documentation

- [`docs/index.md`](docs/index.md): documentation index (architecture, API reference, runbooks, and ADRs).
- [`docs/architecture/overview.md`](docs/architecture/overview.md): top-level system overview.
- [`docs/telemetry-ingest.md`](docs/telemetry-ingest.md) and [`docs/telemetry-analytics.md`](docs/telemetry-analytics.md): transcript ingestion and analytics pipeline.
- [`docs/runbooks/share-service.md`](docs/runbooks/share-service.md): public document share service setup.
- [`CLAUDE.md`](CLAUDE.md): detailed project structure, conventions, and LLM catalog.
- [`AGENTS.md`](AGENTS.md): rules and local verification gates for AI coding agents.

## Getting help

- **Bug reports and feature requests**: open an issue using the [issue templates](https://github.com/abhirupghosh/neura/issues/new/choose).
- **Security vulnerabilities**: do not open a public issue. Report them privately as described in [`SECURITY.md`](SECURITY.md) via [GitHub private vulnerability reporting](https://github.com/abhirupghosh/neura/security/advisories/new).

## Contributing and maintainer

Neura is maintained by Abhirup Ghosh ([@abhirupghosh](https://github.com/abhirupghosh)).

Issues and pull requests are welcome. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) for development setup, Conventional Commits, and DCO sign-off (`git commit -s`), [`AGENTS.md`](AGENTS.md) if you are using an AI coding agent, and [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) for community standards.

## License

Neura is licensed under the [GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a network service, AGPL-3.0 requires making the corresponding source available to users.
