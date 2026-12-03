# Neura: agent instructions

See [CLAUDE.md](CLAUDE.md) for project structure and conventions.

## Local development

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
- **Alembic migrations** — Run from workspace root: `DATABASE_URL=postgresql+asyncpg://neura:neura-dev@localhost:5433/neura uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head`. Migration `005_seed_users` creates an admin from `NEURA_BOOTSTRAP_ADMIN_EMAIL` / `NEURA_BOOTSTRAP_ADMIN_PASSWORD` when both are set.
- **Test suite** — Uses `GITHUB_WEBHOOK_SECRET=ci-test-secret` per `CLAUDE.md`. Run: `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/ -q`.
- **Frontend has its own lockfile** — `frontend/bun.lock`. Run `bun install` inside `frontend/` separately from the root `package.json`.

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
