## Cursor Cloud specific instructions

### Services Overview

| Service | Port | Start Command |
|---------|------|---------------|
| FastAPI backend | 7892 | `GITHUB_WEBHOOK_SECRET=dev-test-secret DATABASE_URL=postgresql+asyncpg://neura:neura-dev@localhost:5433/neura uv run uvicorn neura.main:app --host 127.0.0.1 --port 7892` |
| Next.js frontend | 7891 | `cd frontend && BACKEND_URL=http://127.0.0.1:7892 NEXTAUTH_SECRET=dev-secret-for-testing bun run dev` |
| Postgres | 5433 | `docker compose up postgres` |
| Redis | 6379 | `redis-server --daemonize yes` |

### Non-obvious gotchas

- **GITHUB_WEBHOOK_SECRET is required** — The `Settings` model has no default for this field. Without it, the app crashes on import. Use `dev-test-secret` for local dev.
- **Local Postgres defaults** — `docker compose up postgres` exposes `neura` on `localhost:5433` with user `neura` and password `neura-dev`.
- **Alembic migrations** — Run from workspace root: `DATABASE_URL=postgresql+asyncpg://neura:neura-dev@localhost:5433/neura uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head`. Seeded test users are created by migration `005_seed_users`.
- **Test suite** — Uses `GITHUB_WEBHOOK_SECRET=ci-test-secret` per `CLAUDE.md`. Run: `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/ -q`.
- **Frontend has its own lockfile** — `frontend/bun.lock`. Run `bun install` inside `frontend/` separately from the root `package.json`.

### Agent E2E frontend testing

Use `docs/runbooks/agent-e2e-testing.md` when a PR changes frontend UI, frontend proxy routes, auth/session behavior, project flows, chat, artifacts, or other user-visible workflows.

Default harness: run the local Next.js frontend from the branch under test against production `neura-auth` and production `neura-api`, create an ephemeral `codex-e2e-<timestamp>@abhirupghosh.com` Better Auth user, record Playwright video under `/tmp/neura-e2e/<run-id>/`, convert WebM to MP4, and leave a PR comment with the environment, flow, assertion, and video artifact location.

Important gotchas:
- Use local HTTPS for production Better Auth because session cookies are secure.
- Do not print `API_AUTH_TOKEN` or test passwords.
- Do not commit generated screenshots, traces, WebM files, or MP4 files.
- Do not connect real Linear/GitHub/Slack integrations unless the PR explicitly changes that integration.

### Standard commands

See `CLAUDE.md` for lint (`uv run ruff check/format`), test (`uv run pytest`), and dependency install (`uv sync --extra dev`) commands.

### Agent documentation retrieval

- Discover the project-local CLI script from package metadata before assuming a global command is on `PATH`. In this repo, `uv run neura ...` is the reliable form.
- Start unknown documentation tasks with `<project-script> docs plan "<task>" --format json`.
- Use `<project-script> docs explain <path-or-doc-id> --format json` for a specific doc path or `doc_id`.
- Use `<project-script> docs read <path-or-doc-id> --format json` to read the bounded source document returned by `plan` or `explain`.
- Follow typed relationships and `recommended_next_docs` before broadening the search.
- Do not load whole doc trees by default. Load the planned or explained page, then only the linked or retrieved pages needed for the task.
- After changing docs, metadata, chunks, or embeddings, run `<project-script> docs index check --format json` and rebuild with `<project-script> docs index build --with-embeddings` when stale.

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
