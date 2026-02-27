# Neura — Multi-Source Agent Platform

## Quick Reference

```bash
uv sync --extra dev          # Install all dependencies
uv run pytest                # Run tests with coverage
uv run ruff check src tests  # Lint
uv run ruff format src tests # Auto-format
```

## Project Structure

```
src/neura/              # Main package (src-layout)
  agents/               # Agent backends (Claude SDK, CLI, Codex) + OpenRouter proxy
  server/               # FastAPI app, webhook adapters (GitHub, Linear, Slack), middleware
  flows/                # Event-driven workflows (PR review, coding tasks, Slack mentions)
  slack/                # Slack client, Block Kit renderer, markdown converter
  mcp/                  # MCP server configs, transport, health checks
  tools/                # Tool registry, executor, budget tracking
  skills/               # Skill discovery, loading, execution
  memory/               # Chat/repo/user memory stores
  db/                   # SQLAlchemy models, Alembic migrations, repositories
  git/                  # Git repo + worktree management
  github/               # GitHub API client, PR tracker, comment formatting
  config.py             # Pydantic Settings (reads from .env)
  main.py               # FastAPI app factory, entry point
tests/                  # Pytest suite (1200+ tests)
mcp_servers/            # YAML configs for MCP servers (Linear, Greptile, Sentry, GitHub)
```

## CI/CD

**GitHub Actions** — `.github/workflows/ci.yml` *(planned — not yet added to the repo)*

Triggers on push/PR to `main` and `develop`. Two jobs:

| Job    | What it does                              | Blocking? |
|--------|-------------------------------------------|-----------|
| `lint` | `ruff check` + `ruff format --check`      | Yes       |
| `test` | `pytest` with coverage                    | Yes       |

The `test` job sets `GITHUB_WEBHOOK_SECRET=ci-test-secret` (required by Settings model).

## Testing

- Framework: **pytest** with `pytest-asyncio` (auto mode), `pytest-cov`, `pytest-mock`, `respx`
- Config in `pyproject.toml` under `[tool.pytest.ini_options]`
- Coverage target: `src/neura` with term-missing report
- Run a single test: `uv run pytest tests/test_config.py -k test_name`
- Tests that touch Settings must use `Settings(_env_file=None)` to avoid `.env` contamination

## Linting

- **ruff** — configured in `pyproject.toml` under `[tool.ruff]`
- Line length: **100**
- Target: **Python 3.11**
- Rule sets: E, F, I, N, W, UP, B, SIM
- isort knows `neura` as first-party

## Key Conventions

- All source under `src/neura/` (src-layout, built with hatchling)
- `from __future__ import annotations` in every module
- Async-first: FastAPI, async agent backends, async Slack client
- Pydantic Settings for config (`neura/config.py`), reads `.env` automatically
- `dotenv.load_dotenv()` in `main.py` to populate `os.environ` for MCP config resolution
- MCP server configs are YAML files in `mcp_servers/` with `${VAR}` env var interpolation
- Webhook security: HMAC verification for GitHub (`x-hub-signature-256`) and Linear (`linear-signature`)
- Slack output uses `md_to_slack()` converter (`neura/slack/markdown.py`) for Block Kit mrkdwn

## Environment Variables

Required for production:
- `GITHUB_WEBHOOK_SECRET` — HMAC signing secret for GitHub webhooks
- `OPENROUTER_API_KEY` — LLM provider API key
- `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` — Slack integration

Optional:
- `LINEAR_API_KEY`, `LINEAR_WEBHOOK_SECRET` — Linear MCP + webhooks
- `GREPTILE_API_KEY` — Greptile MCP
- `SENTRY_AUTH_TOKEN` — Sentry MCP
- `SLACK_APP_TOKEN` — enables Slack Socket Mode
- `REDIS_URL` — task queue (default: `redis://localhost:6379`)
