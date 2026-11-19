# Neura — Multi-Source Agent Platform

> **Skills:** This repo's Claude/Codex skills come from [agent-skills](https://github.com/abhirupghosh/agent-skills). Run `~/code/agent-skills/scripts/setup.sh` once per machine; per-repo install is automatic via the SessionStart hook.

## Before opening a pull request

Before any PR, including a draft, run the shared
[`ce-code-review`](https://github.com/abhirupghosh/agent-skills#pr-review-workflow)
skill against the intended base and final diff. Resolve blocking findings and
record the reviewed base, HEAD, verdict, and coverage limits in the PR description.
Run the complete installed skill, including its referenced files. Keep all
existing repository validation and independent review requirements.

## Quick Reference

```bash
uv sync --extra dev                    # Install all dependencies
infisical run -- uv run uvicorn neura.main:app  # Run app with secrets injected from Infisical
uv run pytest                          # Run tests with coverage
uv run ruff check src tests            # Lint
uv run ruff format src tests           # Auto-format

# Two Alembic trees, two databases (ADR-0023). Use the right -c flag.
infisical run -- uv run alembic upgrade head                            # Main app DB
infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head   # Telemetry (Timescale) DB
```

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
  sandbox/              # Background coding harness: Modal provider, runtimes, orchestrator MCP client (NEURA-636)
  telemetry/            # Analytics derivation: event projection, session shape, parallelism, transitions (NEURA-645)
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

## Background Coding Harness (`src/neura/sandbox/`, NEURA-636)

A background coding agent: a trigger (Linear assign/@mention, Slack, cron) dispatches an arq job that runs a coding agent in a **Modal** sandbox, which **claims its GitHub Issue through the existing `agent-orchestrator` MCP** (the sandbox is a *client* — the orchestrator is never modified), opens a PR, and moves the ticket to **In Review** (a human merges & closes). Patterns adopted from [ColeMurray/background-agents](https://github.com/ColeMurray/background-agents) (Open-Inspect); Cloudflare/D1 deliberately **not** brought in — Neura's FastAPI + Postgres + arq/Redis are the control plane.

- **Default runtime: Codex CLI** authed by a **ChatGPT-account OAuth** (`~/.codex/auth.json`, `auth_mode="chatgpt"`, `tokens.{access_token,refresh_token,account_id}`); `codex exec --json` is headless + streams the event log. OpenCode + [Pi](https://github.com/earendil-works/pi) are P2 alternates. **Per-user auth** (P2): each employee registers via `neura codex connect`; sessions run on the actor's own subscription/limit.
- **Key files:** `sandbox/providers/base.py` (`SandboxProvider` ABC, `SandboxConfig`/`SandboxRunResult`), `sandbox/providers/modal.py` (**imports `modal` lazily** so the module loads without creds — keeps it test-mockable), `sandbox/orchestrator_client.py` (async httpx MCP client; canonical tool names isolated in module constants so the NEURA-619 `/mcp/agent-workbench` rename is a one-line change), `flows/coding_session.py`, `queue/jobs/coding_session.py`, `db/.../code_session*` + migration `050`.
- **Off by default:** the whole path is gated behind `settings.CODING_HARNESS_ENABLED` (False). Cron coding rides the Project 014 Automations primitive, not a new scheduler.
- **Docs:** spec [`docs/projects/015-background-coding-harness/spec.md`](docs/projects/015-background-coding-harness/spec.md), ADR [`docs/decisions/0022-modal-sandbox-coding-harness.md`](docs/decisions/0022-modal-sandbox-coding-harness.md), P0 spike findings [`docs/projects/015-background-coding-harness/p0-spike-findings.md`](docs/projects/015-background-coding-harness/p0-spike-findings.md). Modal auth: `MODAL_TOKEN_ID`/`MODAL_TOKEN_SECRET` in Infisical.

## CI/CD

**GitHub Actions** — `.github/workflows/ci.yml`

Triggers on push/PR to `main` and `develop`. Three jobs:

| Job                | What it does                                              | Blocking? |
|--------------------|-----------------------------------------------------------|-----------|
| `lint`             | `ruff check` + `ruff format --check`                      | Yes       |
| `test`             | `pytest` with Node.js 22 + GitNexus graph build           | Yes       |
| `gitnexus-impact`  | PR-only: GitNexus `detect_changes` in step summary        | No        |

The `test` job sets `GITHUB_WEBHOOK_SECRET=ci-test-secret` (required by Settings model) and installs GitNexus v1.5.3 to build the knowledge graph before running tests.

## Testing

- Framework: **pytest** with `pytest-asyncio` (auto mode), `pytest-cov`, `pytest-mock`, `respx`
- Config in `pyproject.toml` under `[tool.pytest.ini_options]`
- Coverage target: `src/neura` with term-missing report
- Run a single test: `uv run pytest tests/test_config.py -k test_name`
- Tests that touch Settings must use `Settings(_env_file=None)` to avoid `.env` contamination

## Agent E2E Frontend Testing

When a PR changes `frontend/`, frontend proxy routes, auth/session behavior, project flows, chat, artifacts, or other user-visible workflows, agents should record an end-to-end browser test and attach the result to the PR.

Use the runbook in `docs/agent-e2e-testing.md`. The default harness is a local Next.js frontend from the branch under test, pointed at production `neura-auth` and production `neura-api`, with an ephemeral `codex-e2e-<timestamp>@abhirupghosh.com` Better Auth user. Run the local frontend over HTTPS because Better Auth sets secure cookies. Keep generated screenshots and videos under `/tmp/neura-e2e/<run-id>/`; do not commit them.

Minimum chat/project UI coverage:
1. Sign in as the ephemeral test user.
2. Create a project with no Linear or GitHub integration.
3. Open the project `Chat` tab.
4. Open artifact and model/reasoning controls.
5. Send a deterministic prompt.
6. Verify both the visible assistant response and persisted `/api/proxy/chats/:id/messages` state.

For frontend changes, leave a PR comment with the environment, test user email prefix, covered flow, assertion, and MP4 video artifact location.

### Mobile testing

The mobile-friendly initiative (NEURA-501 epic, Phases 0-7) ships a dedicated Playwright config that emulates five real devices: iPhone SE (320), iPhone 14 (390), Pixel 7 (412), iPad Mini (768 — sits exactly on Tailwind `md`), and iPad Pro 11 (834). Specs live under `frontend/e2e/mobile/`.

```bash
cd frontend && bun run e2e:mobile                              # all 5 devices
cd frontend && bun run e2e:mobile --project="iPhone 14"        # one device
```

Two run modes:
- **CI / unauthed (default):** spins a local `bun run dev` over HTTP at `127.0.0.1:7894`; auth-gated tests auto-skip via `test.skip(!HAS_AUTH, ...)`.
- **Local against prod:** spin the HTTPS frontend at `https://localhost:7893` per the runbook, then `E2E_BASE_URL=https://localhost:7893 E2E_AUTH_AVAILABLE=1 bun run e2e:mobile`.

Per-device WebM videos + failure screenshots land in `/tmp/neura-e2e/mobile/` (or `$E2E_MOBILE_OUTPUT_DIR`). Convert WebM → MP4 with the ffmpeg snippet in the runbook, then attach it to the relevant GitHub Issue (`owner/repo#number`) via the agent-workbench evidence upload flow (`create_evidence_upload` → presigned curl → `complete_evidence_upload`). **Do not commit videos or screenshots to the repo.**

When backfilling evidence for an auth-gated spec that previously skipped: see `docs/agent-e2e-testing.md` → "Lessons from wave 2" → item 6.

CI runs the `mobile-e2e` job in `.github/workflows/ci.yml` on every PR. Promote to a required check via GitHub branch protection once the suite has been green for ~10 PRs (`gh api repos/abhirupghosh/neura/branches/main/protection`).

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

## Seed Users (Railway / Production Database)

The users table is seeded via Alembic migration `005_seed_users`. Three default accounts are created:

| Email | Password | Role | Purpose |
|-------|----------|------|---------|
| `abhirup.ghosh@abhirupghosh.com` | `***REMOVED***` | admin | Primary admin account |
| `test@abhirupghosh.com` | `***REMOVED***` | admin | QA / integration testing |
| `agent@abhirupghosh.com` | `***REMOVED***` | agent | Agent self-service (slot: `default`) |

**Management script** (requires `DATABASE_URL` or `POSTGRES_*` env vars; local Docker Compose default is `postgresql+asyncpg://neura:neura-dev@localhost:5433/neura`):

```bash
uv run python scripts/seed_users.py          # Insert missing seed users
uv run python scripts/seed_users.py --reset   # Delete and re-create seed users
uv run python scripts/seed_users.py --list    # Show all users in the database
```

If login fails after a fresh deploy, verify:
1. Migration 005 ran: `SELECT * FROM users;` should show 3 rows
2. If empty, run the seed script or trigger `alembic upgrade head`
3. If password mismatch, use `--reset` to regenerate bcrypt hashes

## Environment Variables

**Secrets live in Infisical, not `.env`.** Project: `neura` (workspace `***REMOVED***`). All environments (`dev`, `staging`, `prod`) resolve to the same set of values via secret-imports from `prod` — single source of truth. The repo is linked via `.infisical.json` with `prod` as the default.

- **Run anything that needs env vars** through `infisical run -- <cmd>` (e.g. `infisical run -- uv run uvicorn neura.main:app`, `infisical run -- pytest`). Do **not** rely on `.env` for new work.
- **Read a value:** `infisical secrets get <KEY> --env=prod --plain`
- **Update a value:** `infisical secrets set --env=prod KEY=value` — propagates to all environments via the imports. Never set values on `dev`/`staging` directly; they're meant to stay empty so the import resolves to prod.
- **Add a new secret:** set it on `prod` only. Update `.env.example` (not `.env`) if it should be documented.
- **CI / containers:** authenticate with a machine identity and use `infisical run` or `infisical export`. Do not copy secrets into Dockerfiles or `.env` files.

Required for production:
- `GITHUB_WEBHOOK_SECRET` — HMAC signing secret for GitHub webhooks
- `AI_GATEWAY_API_KEY` — Vercel AI Gateway key; every LLM call (see "LLM provider" above)
- `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` — Slack integration

Optional:
- `NOTION_TOKEN` — Notion internal connection token for workspace/page ingestion
- `LINEAR_API_KEY`, `LINEAR_WEBHOOK_SECRET` — Linear webhook ingest (integration source)
- `GREPTILE_API_KEY` — Greptile MCP
- `SENTRY_AUTH_TOKEN` — Sentry MCP
- `SLACK_APP_TOKEN` — enables Slack Socket Mode
- `REDIS_URL` — task queue (default: `redis://localhost:6379`)
- `DESIGN_SYSTEM_DATABASE_URL` — design-system Postgres (read-only `design_system_reader` role). In production this points at the separate `design_system` database on the same Railway `Postgres` service/instance as the Neura project; it is **not** the main app `DATABASE_URL` database. Used by the backend `/design-system` API **and** at frontend build time by `frontend/scripts/sync-design-tokens.ts` to render `tokens.generated.css` / `tokens.generated.json`. Set this in the **root** `.env.local` (gitignored) — `frontend/.env.local` is tracked and must not hold credentials.

---

## Agent Workflow & Automation

All agents in this repo (including subagents spawned via the Task tool) operate under a shared development workflow enforced by hooks, commands, skills, and permissions configured in `.claude/`.

### Slash Commands

| Command | Purpose |
|---------|---------|
| `/implement <owner/repo#N>` | End-to-end: fetch GitHub Issue (any Neura repo), plan, branch, implement phase-by-phase, test, PR, comment the issue |
| `/commit-phase <desc>` | Lint + format + test, then commit current work as an atomic phase |
| `/push-pr [owner/repo#N]` | Pre-flight checks (pytest, ruff), push, create PR; link the GitHub Issue when one is given |
| `/check-pr-loop [PR#]` | Poll Greptile review 4x at 15-min intervals, auto-fix addressable comments |
| `/update-ticket <owner/repo#N> <status> <notes>` | Comment a GitHub Issue (any repo) |
| `/log-bug [summary]` | Log a bug fix on the linked GitHub Issue + local journal |

### Active Hooks

| Hook | Trigger | Effect |
|------|---------|--------|
| Branch protection | PreToolUse on Edit/Write | Blocks file edits on `main` or `develop` — must use feature branch |
| Auto-lint | PostToolUse on Edit/Write | Runs `ruff check` on edited `.py` files, blocks on errors |
| Commit reminder | PostToolUse on Bash | Nudges when 5+ uncommitted files and 20+ min since last commit |
| Completeness check | Stop | Blocks stopping if phases uncommitted, tests not run, or a claimed GitHub Issue was never commented |
| Context loader | SessionStart | Loads git status, open PR, and any GitHub Issue ref from the branch name |

### Workflow Agents

| Agent | Location | MCP Access | Purpose |
|-------|----------|------------|---------|
| `feature-implementer` | `.claude/agents/feature-implementer.md` | All (inherits) | Full-access agent for end-to-end feature implementation |
| `ticket-manager` | `.claude/agents/ticket-manager.md` | `gh` + workbench | GitHub Issue operations (`owner/repo#number`) |
| `greptile-monitor` | `.claude/agents/greptile-monitor.md` | Greptile only | PR review monitoring, auto-fix, re-check until >= 4/5 |
| `pre-pr-reviewer` | `.claude/agents/pre-pr-reviewer.md` | All (inherits) | Branch diff review: correctness, security, testing, architecture |

### Implementation Team Agents

Specialized teammates for parallel implementation work. Each runs in an isolated worktree with `permissionMode: bypassPermissions` and has domain-specific patterns embedded as its system prompt.

| Agent | Location | Owns | Description |
|-------|----------|------|-------------|
| `frontend` | `.claude/agents/frontend.md` | `frontend/` | Next.js 16, React 19, Tailwind 4, shadcn, SWR, SSE, NextAuth |
| `backend` | `.claude/agents/backend.md` | `src/neura/` (app logic) | FastAPI, Pydantic, async agents, flows, webhooks, MCP, tools |
| `database` | `.claude/agents/database.md` | `src/neura/db/`, `memory/`, `redis_keys.py` | Postgres (asyncpg), Alembic migrations, repository pattern, Redis |
| `frontend-testing` | `.claude/agents/frontend-testing.md` | `tests/test_browser_*` | Browser tests (agent-browser CLI), React component tests |
| `e2e-testing` | `.claude/agents/e2e-testing.md` | Integration/E2E tests | Multi-layer tests: API → backend → DB → external services |
| `backend-testing` | `.claude/agents/backend-testing.md` | `tests/test_*.py` | pytest unit tests for all src/neura/ modules (1200+ tests) |
| `infrastructure` | `.claude/agents/infrastructure.md` | CI/CD, Docker, ops | GitHub Actions, uv, Alembic execution, Redis/Postgres config |

All agents use `permissionMode: bypassPermissions` (sandboxed environment) and preload the `neura-dev-workflow` skill. Each embeds full codebase patterns as its system prompt — they know the project conventions, commit workflow, quality gates, and GitHub Issue tracking.

### Subagent Delegation Table

| Task | Delegate To | Why |
|------|-------------|-----|
| React/Next.js components, pages, styling | `frontend` | Knows component patterns, SWR, Tailwind, routing |
| FastAPI routes, Pydantic models, agents, flows | `backend` | Knows async patterns, middleware, MCP, error hierarchy |
| Schema changes, migrations, repositories, Redis | `database` | Knows Postgres patterns, Alembic, repository pattern, key namespacing |
| Browser test definitions, frontend test infra | `frontend-testing` | Knows agent-browser CLI, TestClient, browser test API |
| Full-stack integration tests, webhook pipelines | `e2e-testing` | Knows respx, multi-layer assertions, E2E patterns |
| Unit tests for src/neura/ modules | `backend-testing` | Knows 1200+ test codebase, fixtures, mocking patterns |
| CI/CD, Docker, deployment, env config | `infrastructure` | Knows uv, GitHub Actions, Alembic ops, Redis/Postgres config |
| GitHub Issue management | `ticket-manager` | Scoped to `gh issue` + workbench `ticket_id=owner/repo#number` |
| Greptile review monitoring | `greptile-monitor` | Scoped to Greptile MCP + file editing for fixes |
| Internal code review before PR | `pre-pr-reviewer` | Read-only analysis with full context |
| Log a bug fix | Parent agent via `/log-bug` | Needs current session context |

**MCP access rule**: If a subagent specifies a `tools:` list without MCP entries, it CANNOT access MCP servers. The parent silently falls back to running those calls itself. To grant MCP access, either omit `tools:` entirely (inherits all), use wildcards (`mcp__greptile__*`), or list tools explicitly.

### Skills

Skills come from the central [agent-skills](https://github.com/abhirupghosh/agent-skills) registry.
One-time machine setup installs everything (gstack, shared engineering/docs/security
skills, gitnexus wrappers, settings, SessionStart hook):

```bash
git clone https://github.com/abhirupghosh/agent-skills.git ~/code/agent-skills
~/code/agent-skills/scripts/bootstrap.sh
```

After that, the first Claude/Codex session in this repo auto-installs neura's
repo-specific skills (`neura-dev-workflow`) into `.claude/skills/` and
`.agents/skills/`. No manual command needed.

| Skill | Source | Purpose |
|-------|--------|---------|
| `neura-dev-workflow` | agent-skills (`repo-specific/neura/`) | Encodes golden rules: no direct main commits, one commit per phase, tests before PR, linked GitHub Issues stay current, Greptile >= 4/5 |
| `docs-system` | agent-skills (`docs/`) | Router for documentation work: progressive-disclosure sub-skills for `pr-page`, `feature-spec`, `adr`, `runbook` plus shared references and templates |
| `gitnexus-*` | agent-skills (`engineering/`) | Six skills wrapping the GitNexus MCP tools (guide, cli, exploring, impact-analysis, debugging, refactoring) |
| pepper/scaffold/secret-scanner/plan/etc. | agent-skills (`engineering/`, `security/`) | Generic Neura engineering skills available in every repo |

To edit any skill, edit it in agent-skills and push there — changes propagate
on the next sync (within a session via the SessionStart hook).

### MCP Servers (`.mcp.json`)

Project-scoped MCP servers are available to **all agents including subagents**:

| Server | URL | Purpose |
|--------|-----|---------|
| `greptile` | `https://mcp.greptile.com/sse` | Greptile PR review (fetch reviews, scores, comments) |

#### Neura also **hosts** an MCP server

In addition to consuming the third-party MCP servers above, Neura serves its own MCP endpoint at `POST /mcp/design-system` (Streamable HTTP transport, bearer-auth — shared `API_AUTH_TOKEN` for reads, per-user tokens required for writes and destructive operations). It exposes both read and write access to the design-system Postgres (62 tools total: 26 reads — `search_components`, `get_section`, `get_canonical_image`, `search_schema_docs`, … — plus 21 writes — 12 create/add (`create_component`, `add_section_component`, …) + 1 batch composition (`set_children`) + 1 bulk seed (`seed_block_graph`) + 1 lifecycle (`submit_for_review`, draft → proposed) + 1 natural-key token patch (`update_token`) + 1 prototype promotion (`promote_prototype_to_canonical`) + 1 block-code write (`set_block_code`) + 3 shotgun writes (`trigger_shotgun`, `submit_prototype_feedback`, …) — plus 7 block deletes (`delete_component`, …, `delete_token` — soft sets `status='deprecated'`; hard issues `DELETE FROM` with structured FK protection) — plus 4 link removes (`remove_section_component`, …, re-densify positions in the same transaction) — plus 2 introspection (`fetch_docs`, `list_block_schemas`) — plus 1 refresh (`refresh_views`)) and three doc resources (`design-system://schema-doc`, `design-system://agent-guide`, `design-system://field-docs`). Wiring instructions and the full tool list live in `src/neura/design_system/docs/MCP_CLIENT_SETUP.md`. This is how external Claude Code / Codex agents (`design-system-schema`, `neura-frontend`) compose UI from canonical primitives without re-implementing SQL. **Write surface:** designer agents holding a per-user bearer can seed components/sections/screens/pages/flows/sequences/tokens end-to-end via MCP — `seed_block_graph` lands a full block tree in one transaction with natural-key idempotency (re-running the same tree is a no-op; `idempotency_key` short-circuits via the `seed_runs` audit table), and `set_children` reconciles a single parent's child list. Each create stamps `status='draft'` with a paired `revisions` audit row in the same transaction. `submit_for_review` lifts a block from `draft` → `proposed`; approval past `proposed` (to `approved` / `rejected`) stays a human UI action. **Status gate:** every `list_*` / `search_*` tool defaults to `status='approved'`; during the bootstrap phase (today) every block is `status='draft'`, so callers should pass `include_drafts=true` to see the seeded library. The flag widens to `['approved', 'draft']` only — `proposed`/`rejected`/`deprecated` stay hidden, and an explicit `status=…` always wins. **Refresh:** `refresh_views` is per-user-gated and available to every authenticated Neura user — call it after seeding rows to make them surface in the view-backed `list_*` / `search_*` tools without waiting for a cron tick. Public setup URL: https://api.neura.abhirupghosh.com/mcp/design-system/setup

Neura hosts a consolidated **agent-workbench** MCP at **`POST /mcp/agent-workbench`** (Streamable HTTP, bearer-auth, Python `mcp` 2.x / protocol `2026-07-28` with `2025-11-25` dual-era). Evidence is a generic blob (`agent_workbench.evidence`) plus optional GitHub attachments (`evidence_link`: PR / issue / branch). Renderable media: PNG, JPEG, WebP, WebM, MP4. `upload_evidence` is base64 (tiny files only). Larger files: `create_evidence_upload` → curl (presigned, no token in the curl) → `complete_evidence_upload`, or `POST /api/evidence` with a per-user bearer from `~/.config/neura/api-token` (0600). WebM is transcoded to MP4 asynchronously. Player: `/evidence/{id}` (any logged-in Neura user). Ticket tools take `ticket_id=owner/repo#number` (GitHub Issue); NEURA-* is rejected on writes. Legacy `/mcp/pr-evidence`, `/mcp/agent-memory`, and `/mcp/agent-orchestrator` servers are deleted. Setup: https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup. Client guide: `src/neura/workbench/docs/agent_workbench_setup.md`.

### Permissions (Sandboxed Environment)

All Claude Code instances run in sandboxed environments. Permissions in `.claude/settings.json` broadly allow:
- **Git/GitHub**: `git *`, `gh *`
- **Quality gates**: `uv run pytest*`, `uv run ruff*`, `uv sync*`, `ruff *`
- **File operations**: `Read(*)`, `Edit(*)`, `Write(*)`, `Glob(*)`, `Grep(*)`
- **Web/search**: `WebFetch(*)`, `WebSearch(*)`
- **Subagents**: `Task(*)`
- **MCP tools**: `mcp__greptile__*`, `mcp__claude_ai_Sentry__*`, `mcp__plugin_greptile_greptile__*`, `mcp__gitnexus__*`

**Denied**: `git push * main`, `git push * develop`, `rm -rf *`

### Bug Journal (Agent Learning System)

Bugs are logged on the **linked GitHub Issue** (any Neura repo, `owner/repo#number`) and cached locally in `.claude/bugs/JOURNAL.md`. Every `fix` commit must be accompanied by a `/log-bug` entry that captures:
- Root cause, fix applied, and actionable lesson learned
- The reviewer comment (Greptile or human) that triggered the fix, if applicable
- Tags for searchability

**Before starting any implementation**, read `.claude/bugs/JOURNAL.md` for lessons related to the code you're about to touch. When 3+ bugs share a root cause pattern, a `## Recurring Patterns` section is added to the journal to codify the rule.

### Session learnings (`/wrap-up` · `/recall`)

Run `/wrap-up` at session end to capture reusable learnings; `/recall <topic>` at the start to surface prior ones (agent-skills). Routing:
- **Org-wide, reusable** → [`abhirupghosh/agent-learnings`](https://github.com/abhirupghosh/agent-learnings) (one file per learning → `main`) + Gbrain for recall.
- **Code bug + fix** → `.claude/bugs/JOURNAL.md` (+ `/log-bug` on the GitHub Issue, see above) — the distilled, reusable lesson is also mirrored to `agent-learnings`.

### For Orchestrator / Long-Running Agents

Workflow enforcement is handled by Claude Code hooks and slash commands configured in `.claude/`. On session start, the `session-start-context` hook automatically loads the current git branch, uncommitted file count, recent commits, open PR info, and any GitHub Issue ref (`owner/repo#number`) extracted from the branch name. During work, a `PreToolUse` hook blocks any file edits on `main` or `develop` (agents must create feature branches), a `PostToolUse` hook runs `ruff check` on every edited Python file and blocks on lint errors, and a `post-bash-commit-reminder` hook nudges agents to commit when 5+ files have been uncommitted for 20+ minutes. When stopping, a prompt-based `Stop` hook evaluates whether all phases were committed, tests were run, a PR was created (if the feature is complete), and a claimed GitHub Issue was commented — blocking the stop if anything is missing. Agents have access to these slash commands: `/implement <owner/repo#N>` for end-to-end GitHub-Issue-to-PR workflows (any Neura repo), `/commit-phase <description>` for atomic phase commits with lint and test gates, `/push-pr [owner/repo#N]` for pre-flight-checked PR creation (omit the issue section when there is no issue), `/check-pr-loop` for automated Greptile review monitoring across up to 4 cycles at 15-minute intervals, `/update-ticket <owner/repo#N> <status> <notes>` for issue comments, and `/log-bug [summary]` for documenting fixes with root cause, lesson learned, and reviewer attribution on the GitHub Issue. A `pre-pr-reviewer` agent is available for internal code review before PR creation, scoring changes on correctness, security, testing, code quality, and architecture. The `neura-dev-workflow` skill encodes the golden rules: never commit to main/develop, one commit per logical phase, tests and lint must pass before any PR, linked GitHub Issues stay current, and Greptile must score >= 4/5 before requesting human review. Every bug fix must be logged via `/log-bug` to the GitHub Issue and the local journal so agents learn from past mistakes over time. Work tracking lives in GitHub Issues on the owning Neura repo, so agent-facing docs anywhere in the org name their tickets as `owner/repo#number`.

## Design system surface — cross-stack at-a-glance (0.3.0)

Neura sits in the middle of a three-repo stack. As of the 0.3.0 release (May 2026) the layout is:

| Repo | Role | Touches Neura how? |
|------|------|---------------------|
| `abhirupghosh/design-system-schema` (a.k.a. **dss**) | Source of truth for canonical design tokens, components, sections, screens, pages, flows. Published to GitHub Packages as **`@abhirupghosh/design-system@0.3.0`**. Reads neura's `design_system` Postgres at *build time* via direct `pg.Pool` + `DESIGN_SYSTEM_DATABASE_URL`, then emits prebuilt React modules + agent-context snapshots into the published bundle. | Read-only Postgres consumer at build time (`scripts/preview/build-screens.ts` walks the `*_full` matviews). Does **NOT** call `/api/design-system/*` HTTP. |
| `abhirupghosh/neura-frontend` | The lifted Next.js consumer app — what used to live as `pepper/apps/web/` is now a standalone repo. Imports `@abhirupghosh/design-system@0.3.0` and renders prebuilt React directly. No runtime structure fetches against neura on the user-facing path. | Talks to neura only via `/api/proxy/*` for chat / artifacts / projects / orchestrator — same surface the Neura dashboard uses. The 0.2.0 `NEURA_USE_FIXTURE=false` runtime fetch of design-system structure is **gone** in 0.3.0. |
| `abhirupghosh/neura` (this repo) | Hosts the `design_system` Postgres + matviews, the `/api/design-system/*` HTTP read API, and the `mcp__neura-design-system__*` MCP write surface for designer agents (Claude Code / Codex). | Owns the DB + HTTP + MCP. |

### What 0.3.0 means for this repo

**Nothing changes here on the SQL or HTTP contract.** Per locked Decision 5 of the 0.3.0 plan, neura ships **no schema migrations and no API shape changes in 0.3.0**:

- `screen_full`, `section_full`, `page_full`, `flow_full` matview columns are unchanged from 0.2.0 (verified by `psql $DESIGN_SYSTEM_DATABASE_URL -c "\d+ design_system.screen_full"`).
- `_unpack_full_view_payload` at `src/neura/design_system/models.py:502` keeps the `nested_sections` ↔ `child_sections` reconciliation block intact.
- `SectionFull.nested_sections` still carries `alias="child_sections"` at `src/neura/design_system/models.py:629`.
- `/api/design-system/*` JSON shape is byte-stable for the consumers that still depend on it (cross-repo MCP automation tooling, the future bespoke editor surface on the dss side, one-off curl debugging).

The **dss build pipeline does not touch the HTTP API** — it reads the `design_system` Postgres directly via `pg.Pool` + `DESIGN_SYSTEM_DATABASE_URL`. The `/api/design-system/*` HTTP surface is no longer the user-facing rendering path; the canonical consumer (`neura-frontend`) reads structure from the published `@abhirupghosh/design-system@0.3.0` bundle at build time, not from neura at runtime.

### What's deferred to 0.4.0

Agent context (the JSONB metadata that decorates each screen / section / atom — `purpose`, `tags`, `tools`, `input_value`, etc.) is **NOT in neura's DB or HTTP API in 0.3.0**. dss 0.3.0 carries agent context as hand-authored TSX wrappers in the generated `screens/<slug>/` modules; the snapshot is assembled at the dss build step and exposed to consumers via `@abhirupghosh/design-system/screens/<slug>` and a `window.__NEURA_FETCH_SNAPSHOT__("<slug>")` browser helper.

0.4.0 will move that agent-context surface into the DB so neura can serve it via the existing HTTP/MCP contracts. Expected shape (NOT yet present — do not add now):

- Raw-SQL migration `migrations/012_agent_context_jsonb.sql` adding `agent_context jsonb` to `components` / `sections` / `screens` / `pages` / `flows`.
- Matview rebuild + `section_tree_jsonb()` widening to carry agent context through nested-section flattening.
- New Pydantic `agent_context: dict | None` fields on `ComponentFull` / `SectionFull` / `ScreenFull` / `PageFull` / `FlowFull`.
- New MCP write tools: `set_agent_context(kind, slug, agent_context)` and equivalent patch entries on the existing `update_*` family.

Until that work lands, anyone asking "where does agent context live?" should be pointed at dss (`src/screens/<slug>/agent-context.ts` per screen and the `AgentContext` wrapper in `src/agent-context/`). The dss → frontend → neura split is documented in the dss repo's `AGENTS.md` under the `dss as a published library` section.

<!-- gitnexus:start -->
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

## PR Lens pre-PR checklist

Before marking any PR ready for review, follow [.github/PR_LENS.md](.github/PR_LENS.md):
author a graph from the final committed diff, run
`bash scripts/pr-lens-pre-pr.sh origin/main`, visually inspect the rendered SVGs,
and attach reviewer-accessible evidence in the PR description. Refresh after
any commit or base change. Keep a PR draft if attachment is blocked. This adds to
the existing tests, lint, formatting and independent-review requirements.
