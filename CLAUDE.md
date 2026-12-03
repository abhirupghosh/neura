# Neura: Multi-Source Agent Platform

Guidance for coding agents (Claude Code, Codex, and others) and human contributors.

## Quick Reference

```bash
uv sync --extra dev                    # Install all dependencies
cp .env.example .env                   # Then fill in the values you need
uv run uvicorn neura.main:app          # Run the API
uv run pytest                          # Run tests with coverage
uv run ruff check src tests            # Lint
uv run ruff format src tests           # Auto-format

# Two Alembic trees, two databases (ADR-0023). Use the right -c flag.
uv run alembic upgrade head                            # Main app DB
uv run alembic -c alembic_telemetry.ini upgrade head   # Telemetry (Timescale) DB
```

## Optional PR-review engine

The live PR-review feature (`src/neura/reviews`, `src/neura/reviews_mcp`) needs the
separately distributed `neura_review` package. Without it, review dispatch stays off
(an empty repo allowlist) and the review test suites skip.

## Documentation

- Start at `docs/index.md` and the `CLAUDE.md` in the relevant `docs/` subdirectory, then follow links and `related_docs` in the page frontmatter. Search with `rg` rather than loading whole doc trees.
- After changing docs or their frontmatter, run `uv run neura docs check --format json` (the CI `Docs` job runs the same check).

## Project Structure

```
src/neura/              # Main package (src-layout)
  agents/               # Chat agent (chat_agent, gateway_chat) + tool schemas
  llm/                  # Vercel AI Gateway client (gateway.py) + GPT-6 model catalog (models.py)
  server/               # FastAPI app, webhook adapters (GitHub, Linear, Slack), middleware
  flows/                # Event-driven workflows (Slack mentions, merge cleanup)
  slack/                # Slack client, Block Kit renderer, markdown converter
  mcp/                  # MCP server configs, transport, health checks
  tools/                # Tool registry, executor, budget tracking
  skills/               # Skill discovery, loading, execution
  memory/               # Chat/repo/user memory stores
  sandbox/              # Background coding harness: Modal provider, runtimes, orchestrator MCP client
  telemetry/            # Analytics derivation: event projection, session shape, parallelism, transitions
  db/                   # asyncpg pool, dataclass row-mirror models, raw-SQL repositories, Alembic migrations
  git/                  # Git repo + worktree management
  github/               # GitHub API client, PR tracker, comment formatting
  browser/              # Browser testing (provider, executor, crypto)
  config.py             # Pydantic Settings (reads from .env)
  main.py               # FastAPI app factory, entry point
tests/                  # Pytest suite (1200+ tests)
mcp_servers/            # YAML configs for MCP servers (Greptile, Sentry, GitHub, Codex, agent-workbench)
daemons/code-telemetry  # Git submodule: laptop transcript daemon (personal Neura API token)
```

> **DB layer is NOT SQLAlchemy ORM.** `db/models/` are plain `@dataclass` row-mirrors (enum-like fields are `typing.Literal`; DB enforces via `TEXT` + `CHECK`, not native PG enums). `db/repositories/` are raw-SQL subclasses of `BaseRepository` (`%s` placeholders, `_encode`/`_decode` helpers, `RETURNING`). Model `automation.py` / `automation_repo.py` are the canonical pattern. Do not introduce `Mapped`/`mapped_column`.

> **Database topology (ADR-0027, supersedes the OLTP half of ADR-0023).** One OLTP Postgres: the main app DB (`DATABASE_URL`) holds all app tables (`public`), the `agent_workbench` schema (workbench MCP state — `AGENT_WORKBENCH_DATABASE_URL` defaults to `DATABASE_URL`), the `agent_orchestrator` schema, and — after the NEURA-703 phase-2 cutover — the design-system tables in a `design_system` schema resolved via `search_path` (`DESIGN_SYSTEM_DATABASE_URL` survives as a variable but points at the main DB; until phase 2 executes it still points at the legacy standalone `design_system` database). **Alembic owns all migrations** for every schema in the main DB (`alembic.ini`; single tree, head ≥ `065_agent_workbench_home`) — the raw-SQL `migrations/*.sql` tree and the bespoke workbench runner are frozen. The telemetry TimescaleDB (`TELEMETRY_DATABASE_URL`, `alembic_telemetry.ini`) stays a separate instance per ADR-0023; `src/neura/telemetry/` carries the projection logic that feeds its `telemetry_fact_*` tables. Cutover runbook: `docs/runbooks/db-unification-cutover.md`; telemetry runbook: `docs/telemetry-analytics.md`.

## Background Coding Harness (`src/neura/sandbox/`)

A background coding agent: a trigger (Linear assign/@mention, Slack, cron) dispatches an arq job that runs a coding agent in a **Modal** sandbox, which **claims its GitHub Issue through the existing `agent-orchestrator` MCP** (the sandbox is a *client* — the orchestrator is never modified), opens a PR, and moves the ticket to **In Review** (a human merges & closes). Patterns adopted from [ColeMurray/background-agents](https://github.com/ColeMurray/background-agents) (Open-Inspect); Cloudflare/D1 deliberately **not** brought in — Neura's FastAPI + Postgres + arq/Redis are the control plane.

- **Default runtime: Codex CLI** authed by a **ChatGPT-account OAuth** (`~/.codex/auth.json`, `auth_mode="chatgpt"`, `tokens.{access_token,refresh_token,account_id}`); `codex exec --json` is headless + streams the event log. OpenCode + [Pi](https://github.com/earendil-works/pi) are P2 alternates. **Per-user auth** (P2): each employee registers via `neura codex connect`; sessions run on the actor's own subscription/limit.
- **Key files:** `sandbox/providers/base.py` (`SandboxProvider` ABC, `SandboxConfig`/`SandboxRunResult`), `sandbox/providers/modal.py` (**imports `modal` lazily** so the module loads without creds — keeps it test-mockable), `sandbox/orchestrator_client.py` (async httpx MCP client; canonical tool names isolated in module constants so the NEURA-619 `/mcp/agent-workbench` rename is a one-line change), `flows/coding_session.py`, `queue/jobs/coding_session.py`, `db/.../code_session*` + migration `050`.
- **Off by default:** the whole path is gated behind `settings.CODING_HARNESS_ENABLED` (False). Cron coding rides the Project 014 Automations primitive, not a new scheduler.
- **Docs:** spec [`docs/projects/015-background-coding-harness/spec.md`](docs/projects/015-background-coding-harness/spec.md), ADR [`docs/decisions/0022-modal-sandbox-coding-harness.md`](docs/decisions/0022-modal-sandbox-coding-harness.md), P0 spike findings [`docs/projects/015-background-coding-harness/p0-spike-findings.md`](docs/projects/015-background-coding-harness/p0-spike-findings.md). Modal auth: `MODAL_TOKEN_ID`/`MODAL_TOKEN_SECRET`.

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

## LLM provider: Vercel AI Gateway, GPT-6 models

Every Neura LLM call goes through the **Vercel AI Gateway** OpenAI-compatible API
(`https://ai-gateway.vercel.sh/v1`, `AI_GATEWAY_API_KEY`) via `neura.llm.gateway.gateway_client()`.
OpenRouter is gone (no `OPENROUTER_API_KEY`, no provider pins, no `:nitro` ids). ADR:
[`docs/decisions/0029-vercel-ai-gateway-gpt6.md`](docs/decisions/0029-vercel-ai-gateway-gpt6.md).

- **Catalog** (`src/neura/llm/models.py`, mirrored by `frontend/src/components/chat/IntelligencePicker.tsx`):
  `CHAT_MODELS` is the only set the chat and automations APIs accept. Default stays
  `openai/gpt-6.1-sol`. Background work stays on `openai/gpt-6-luna` (titles, to-do capture,
  sales extraction, automation briefs). The interactive list also includes `openai/gpt-6-astra`,
  `openai/gpt-6.1-terra`, Gemini 4 Hydrogen/Argon/Carbon, Claude Sonnet 5.5, Opus 5.5, and
  Haiku 5.5, plus DeepSeek V4.1 Flash, Qwen 4 Max, Llama 4 Maverick, Kimi K3.1 Pro, GLM 5.3,
  Mistral Large 4, and `openai/gpt-oss-120b`. Claude Fable models are not offered.
- **Writes reject, reads fall back:** the chat API and automations API 422 any model outside the catalog;
  stored user prefs / automation `model_config` naming a retired model resolve to the default at read time.
- **Reasoning:** the picker's `low`/`medium`/`high` is sent as the standard `reasoning_effort` field
  when the model accepts it. Otherwise the nearest accepted effort is sent (a tie keeps the higher
  one). Models with no effort control omit the field.
- **Usage/cost:** `LLMUsage.from_response()` records the gateway-reported `usage.cost` (USD) into
  `llm_usage_events.cost_credits` with `metadata.cost_source = "gateway"`; if absent it estimates from the
  catalog list price (`"estimated"`).
- **ZDR, always on:** every request sets `providerOptions.gateway.zeroDataRetention` (no off switch); jev and session digests do too.

# GitNexus — Code Intelligence

This project is indexed by GitNexus as **neura** (33545 symbols, 59002 relationships, 300 execution flows). Use the GitNexus MCP tools to understand code, assess impact, and navigate safely.

> If any GitNexus tool warns the index is stale, run `npx gitnexus analyze` in terminal first.

## Always Do

- **MUST run impact analysis before editing any symbol.** Before modifying a function, class, or method, run `gitnexus_impact({target: "symbolName", direction: "upstream"})` and report the blast radius (direct callers, affected processes, risk level) to the user.
- **MUST run `gitnexus_detect_changes()` before committing** to verify your changes only affect expected symbols and execution flows.
- **MUST warn the user** if impact analysis returns HIGH or CRITICAL risk before proceeding with edits.
- When exploring unfamiliar code, use `gitnexus_query({query: "concept"})` to find execution flows instead of grepping. It returns process-grouped results ranked by relevance.
- When you need full context on a specific symbol — callers, callees, which execution flows it participates in — use `gitnexus_context({name: "symbolName"})`.

## Never Do

- NEVER edit a function, class, or method without first running `gitnexus_impact` on it.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis.
- NEVER rename symbols with find-and-replace — use `gitnexus_rename` which understands the call graph.
- NEVER commit changes without running `gitnexus_detect_changes()` to check affected scope.

## Resources

| Resource | Use for |
|----------|---------|
| `gitnexus://repo/neura/context` | Codebase overview, check index freshness |
| `gitnexus://repo/neura/clusters` | All functional areas |
| `gitnexus://repo/neura/processes` | All execution flows |
| `gitnexus://repo/neura/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
|------|---------------------|
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
