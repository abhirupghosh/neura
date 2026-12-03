# Neura: rules for AI coding agents

This file is the canonical, tool-agnostic rulebook for any AI coding agent working in this
repository (Claude Code, Codex, Cursor, Aider, Gemini, and others). Human contributors follow
the same rules through [CONTRIBUTING.md](CONTRIBUTING.md).

- **Process rules** (gates, scope, secrets, PRs) live here. If another file disagrees with this
  one about process, this file wins.
- **Project knowledge** (architecture, conventions, subsystems, LLM catalog) lives in
  [CLAUDE.md](CLAUDE.md). Read it before changing code in an unfamiliar area.
- **Docs** start at [docs/index.md](docs/index.md) and the `CLAUDE.md` in the relevant `docs/`
  subdirectory.

## AI-assisted contributions

AI-assisted pull requests are welcome. The human who opens the PR is its author and is
accountable for it:

- The human submitter must have read, understood, and be able to explain every line of the
  change. "The agent wrote it" is not an answer to a review question.
- Say in the PR description that an AI tool helped, and which one (the PR template has a
  checkbox for this).
- Do not open PRs autonomously on behalf of a human who has not reviewed them, and do not
  respond to review comments without the human's review.
- Attribution trailers in commits are allowed and encouraged, for example
  `Co-Authored-By: <Agent name> <noreply@example.com>`. They do not replace the human's
  `Signed-off-by` line (see [DCO](CONTRIBUTING.md#developer-certificate-of-origin)).

## Setup

```bash
git submodule update --init --recursive    # daemons/code-telemetry
uv sync --extra dev                        # Python 3.12+ backend and dev tools
cp .env.example .env                       # fill in only what you need; never commit it
(cd frontend && bun install)               # only for frontend work; has its own lockfile
(cd auth-server && bun install)            # only for auth-server work
```

`GITHUB_WEBHOOK_SECRET` has no default, so the app and test suite fail on import without it.
Use any placeholder locally (`dev-test-secret`, or `ci-test-secret` for tests).

### Running the stack locally

| Service | Port | Start command |
|---------|------|---------------|
| Postgres | 5433 | `docker compose up postgres` (user `neura`, password `neura-dev`, db `neura`) |
| Redis | 6379 | `redis-server --daemonize yes` |
| FastAPI backend | 7892 | `GITHUB_WEBHOOK_SECRET=dev-test-secret DATABASE_URL=postgresql+asyncpg://neura:neura-dev@localhost:5433/neura uv run uvicorn neura.main:app --host 127.0.0.1 --port 7892` |
| Auth server (Better Auth) | 4000 | `cd auth-server && DATABASE_URL=postgres://neura:neura-dev@localhost:5433/neura BETTER_AUTH_SECRET=dev-auth-secret FRONTEND_URL=http://localhost:7891 bun run dev` |
| Next.js frontend | 7891 | `cd frontend && BACKEND_URL=http://127.0.0.1:7892 AUTH_SERVER_URL=http://127.0.0.1:4000 bun run dev` |

Apply migrations with
`DATABASE_URL=postgresql+asyncpg://neura:neura-dev@localhost:5433/neura uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head`.
Migration `005_seed_users` creates an admin from `NEURA_BOOTSTRAP_ADMIN_EMAIL` /
`NEURA_BOOTSTRAP_ADMIN_PASSWORD` when both are set.

## Local gates (run before opening a PR)

These mirror `.github/workflows/ci.yml`. Run every gate for the areas your change touches, and
report the commands and results in the PR description. Never push to "see if CI passes".

| Area changed | Commands |
|--------------|----------|
| Any Python (`src/`, `tests/`) | `uv run ruff check src tests` and `uv run ruff format --check src tests` |
| Backend behavior | `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest` (a single test: `uv run pytest tests/test_config.py -k name`) |
| `docs/` or doc frontmatter | `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run neura docs check --format json` |
| Alembic migrations | apply them to a local Postgres (command above); `uv run alembic -c src/neura/db/migrations/alembic.ini heads` must print one head |
| `frontend/` | `cd frontend && bunx tsc --noEmit -p . && bun run lint && bun run test:ci` |
| `auth-server/` | `cd auth-server && bunx tsc --noEmit -p . && bun test` |
| `daemons/code-telemetry` | `cd daemons/code-telemetry && go test ./... -count=1` |

CI also runs Postgres-backed integration tests, a Playwright accessibility gate
(`bun run a11y`), a mobile E2E suite (`bun run e2e:mobile`) and a Docker build. Run those
locally when your change touches what they cover. Tests that need Postgres or Redis skip when
those services are not configured.

## Rules

1. **Gates first.** Run the gates above and fix failures before opening a PR. Do not disable,
   skip, or weaken a test, lint rule, or type check to get green; fix the cause or explain in
   the PR why the test itself was wrong.
2. **One logical change per PR.** Do not bundle drive-by refactors, formatting sweeps,
   dependency bumps, or unrelated fixes. Prefer the smallest change that solves the problem.
   File follow-ups as issues instead of growing the PR.
3. **Never commit secrets.** No `.env` files, API keys, tokens, private keys, credentialed
   connection strings, or real customer data in code, tests, fixtures, docs, or commit
   messages. Use `.env.example` to document a new variable (with an empty value). Tests that
   touch `Settings` must use `Settings(_env_file=None)`.
4. **Do not hand-edit generated or vendored files.**
   - `frontend/src/styles/tokens.generated.css` and `tokens.generated.json` are written by
     `bun run sync-design-tokens`.
   - `uv.lock`, `bun.lock`, `frontend/bun.lock`, `auth-server/bun.lock` change only through
     `uv`/`bun`, and only when the PR is about dependencies.
   - Migrations already on `main` (`src/neura/db/migrations/versions/`,
     `src/neura/db/migrations_telemetry/`) are immutable: add a new revision instead. The raw
     SQL `migrations/*.sql` tree is frozen.
   - `daemons/code-telemetry` is a git submodule; change it in its own repository.
   - `.gitnexus/` is a local index and is git-ignored.
5. **Follow the existing conventions** in [CLAUDE.md](CLAUDE.md): `from __future__ import
   annotations` in every Python module, async-first code, raw-SQL repositories (no SQLAlchemy
   ORM models), ruff line length 100.
6. **Tests come with behavior changes.** New behavior needs a test that fails without the
   change. Bug fixes need a regression test.
7. **Branches and commits.** Work on a branch named `<type>/<short-description>`, never on
   `main`. Use [Conventional Commits](https://www.conventionalcommits.org/) and sign off every
   commit (`git commit -s`). Details: [CONTRIBUTING.md](CONTRIBUTING.md).
8. **No destructive operations.** Do not force-push shared branches, rewrite published history,
   or run commands against databases or services you were not asked to touch.
9. **Security issues** go through private vulnerability reporting
   ([SECURITY.md](SECURITY.md)), never a public issue or PR description.

## Repository agent configuration

`.claude/` ships optional Claude Code configuration that works without any private service:

- A `PreToolUse` hook that blocks edits on `main` and `develop`.
- A `PostToolUse` hook that runs `ruff check` on each edited Python file.
- A `SessionStart` hook that prints git context and, when GitNexus is installed, its index
  freshness.
- A read-only `pre-pr-reviewer` subagent.
- `.claude/bugs/JOURNAL.md`, a log of past bugs and the lessons they taught. Skim the entries
  for the code you are about to touch.

Other agents can ignore `.claude/`; everything they need is in this file.

## GitNexus (optional)

[GitNexus](https://www.npmjs.com/package/gitnexus) builds a local code-intelligence graph
(symbols, callers, execution flows) and exposes it as CLI commands and an MCP server
(configured in `.mcp.json`). It is **optional**: nothing in the contribution process requires
it, and the hooks skip it when it is not installed. CI builds its own graph for a
non-blocking impact summary on PRs.

If you want it:

```bash
npm install -g gitnexus@1.6.3
gitnexus analyze --skip-agents-md   # builds .gitnexus/; the flag keeps it from rewriting this file
```

Useful commands (the MCP server exposes the same operations as tools):

| Command | Use for |
|---------|---------|
| `gitnexus query "<concept>"` | Find the execution flows behind a concept instead of grepping |
| `gitnexus context <symbol>` | A symbol's callers, callees, and the flows it belongs to |
| `gitnexus impact <symbol>` | Blast radius before editing a widely used function or class |
| `gitnexus detect_changes` | Confirm your diff only affects the symbols and flows you expect |

When the tool is available, run `impact` before changing a shared symbol and mention any
HIGH or CRITICAL risk in the PR description.
