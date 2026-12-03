# Neura

Neura is a self-hostable, multi-source agent platform. It connects GitHub, Linear, Slack,
and Notion to LLM-backed agents, and gives coding agents a shared workbench over MCP.

## What's inside

- **API** (`src/neura/`): FastAPI app with webhook adapters for GitHub, Linear and Slack,
  event-driven flows, chat agents, memory stores, and automations.
- **Dashboard** (`frontend/`): Next.js app for chat, projects, artifacts, transcripts and
  analytics. **Auth** lives in `auth-server/` (Better Auth).
- **MCP servers hosted by Neura**: an agent workbench (evidence uploads, tickets, memory)
  and a design-system read/write surface, both over Streamable HTTP with bearer auth.
- **Background coding harness** (`src/neura/sandbox/`): runs a coding agent in a Modal
  sandbox from a trigger (ticket, Slack, cron) and opens a PR. Off by default.
- **Session telemetry**: ingests Claude Code / Codex transcripts shipped by the
  [code-telemetry](https://github.com/abhirupghosh/code-telemetry) daemon
  (`daemons/code-telemetry` submodule) into a TimescaleDB analytics store.
- **LLM access** through the Vercel AI Gateway (OpenAI-compatible); see `src/neura/llm/`.

## Quickstart

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Docker, and
[Bun](https://bun.sh) for the frontend.

```bash
git clone --recurse-submodules https://github.com/abhirupghosh/neura.git
cd neura
cp .env.example .env          # set GITHUB_WEBHOOK_SECRET, AI_GATEWAY_API_KEY, NEURA_BOOTSTRAP_ADMIN_*
docker compose up -d postgres redis
uv sync --extra dev
uv run alembic upgrade head                            # main database
uv run alembic -c alembic_telemetry.ini upgrade head   # only if TELEMETRY_DATABASE_URL is set
uv run uvicorn neura.main:app --port 7892

cd frontend && bun install && BACKEND_URL=http://127.0.0.1:7892 bun run dev
```

Integrations (Slack, Linear, GitHub App, Notion, Modal) are optional and stay off until
their variables are set in `.env`.

### Optional PR-review engine

The live PR-review feature (`src/neura/reviews`) uses a separately distributed
`neura_review` package. Without it, review dispatch stays off and its tests skip.

## Development

```bash
uv run pytest                    # backend tests
uv run ruff check src tests      # lint
uv run ruff format src tests     # format
cd frontend && bun run test      # frontend unit tests
```

Architecture, ADRs and runbooks are under [`docs/`](docs/index.md). Agent-oriented
conventions are in [`CLAUDE.md`](CLAUDE.md).

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and report
security issues privately as described in [SECURITY.md](SECURITY.md).

## License

Neura is licensed under the [GNU Affero General Public License v3.0](LICENSE). If you run
a modified version as a network service, the AGPL requires you to offer its source to
your users.
