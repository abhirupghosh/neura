## Cursor Cloud specific instructions

### Services Overview

| Service | Port | Start Command |
|---------|------|---------------|
| FastAPI backend | 7892 | `GITHUB_WEBHOOK_SECRET=dev-test-secret MYSQL_HOST=localhost MYSQL_PORT=3306 MYSQL_USER=neura MYSQL_PASSWORD=neura-dev MYSQL_DATABASE=neura uv run uvicorn neura.main:app --host 127.0.0.1 --port 7892` |
| Next.js frontend | 7891 | `cd frontend && BACKEND_URL=http://127.0.0.1:7892 NEXTAUTH_SECRET=dev-secret-for-testing bun run dev` |
| MySQL | 3306 | `sudo mysqld --user=mysql --datadir=/var/lib/mysql &` |
| Redis | 6379 | `redis-server --daemonize yes` |

### Non-obvious gotchas

- **MySQL must be started manually** — `systemd` is not available in the Cloud VM. Use `sudo mysqld --user=mysql --datadir=/var/lib/mysql &` and wait ~5s before connecting. Socket permission fix may be needed: `sudo chmod 755 /var/run/mysqld`.
- **DB pool requires MYSQL_PASSWORD** — The bootstrap in `src/neura/bootstrap.py` (line 214) gates DB pool creation on `settings.MYSQL_PASSWORD` being truthy. The dev user `neura` has password `neura-dev`. If the password is empty, login and DB-backed features return 503.
- **GITHUB_WEBHOOK_SECRET is required** — The `Settings` model has no default for this field. Without it, the app crashes on import. Use `dev-test-secret` for local dev.
- **Alembic migrations** — Run from workspace root: `MYSQL_HOST=localhost MYSQL_USER=neura MYSQL_PASSWORD=neura-dev MYSQL_DATABASE=neura uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head`. Seeded test users are created by migration `005_seed_users`.
- **Test suite** — Uses `GITHUB_WEBHOOK_SECRET=ci-test-secret` per `CLAUDE.md`. Run: `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/ -q`.
- **Frontend has its own lockfile** — `frontend/bun.lock`. Run `bun install` inside `frontend/` separately from the root `package.json`.

### Agent E2E frontend testing

Use `docs/agent-e2e-testing.md` when a PR changes frontend UI, frontend proxy routes, auth/session behavior, project flows, chat, artifacts, or other user-visible workflows.

Default harness: run the local Next.js frontend from the branch under test against production `neura-auth` and production `neura-api`, create an ephemeral `codex-e2e-<timestamp>@abhirupghosh.com` Better Auth user, record Playwright video under `/tmp/neura-e2e/<run-id>/`, convert WebM to MP4, and leave a PR comment with the environment, flow, assertion, and video artifact location.

Important gotchas:
- Use local HTTPS for production Better Auth because session cookies are secure.
- Do not print `API_AUTH_TOKEN` or test passwords.
- Do not commit generated screenshots, traces, WebM files, or MP4 files.
- Do not connect real Linear/GitHub/Slack integrations unless the PR explicitly changes that integration.

### Standard commands

See `CLAUDE.md` for lint (`uv run ruff check/format`), test (`uv run pytest`), and dependency install (`uv sync --extra dev`) commands.

<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **damascus-v1** (7309 symbols, 25066 relationships, 300 execution flows). Use the GitNexus MCP tools to understand code, assess impact, and navigate safely.

> If any GitNexus tool warns the index is stale, run `npx gitnexus analyze` in terminal first.

## Always Do

- **MUST run impact analysis before editing any symbol.** Before modifying a function, class, or method, run `gitnexus_impact({target: "symbolName", direction: "upstream"})` and report the blast radius (direct callers, affected processes, risk level) to the user.
- **MUST run `gitnexus_detect_changes()` before committing** to verify your changes only affect expected symbols and execution flows.
- **MUST warn the user** if impact analysis returns HIGH or CRITICAL risk before proceeding with edits.
- When exploring unfamiliar code, use `gitnexus_query({query: "concept"})` to find execution flows instead of grepping. It returns process-grouped results ranked by relevance.
- When you need full context on a specific symbol — callers, callees, which execution flows it participates in — use `gitnexus_context({name: "symbolName"})`.

## When Debugging

1. `gitnexus_query({query: "<error or symptom>"})` — find execution flows related to the issue
2. `gitnexus_context({name: "<suspect function>"})` — see all callers, callees, and process participation
3. `READ gitnexus://repo/damascus-v1/process/{processName}` — trace the full execution flow step by step
4. For regressions: `gitnexus_detect_changes({scope: "compare", base_ref: "main"})` — see what your branch changed

## When Refactoring

- **Renaming**: MUST use `gitnexus_rename({symbol_name: "old", new_name: "new", dry_run: true})` first. Review the preview — graph edits are safe, text_search edits need manual review. Then run with `dry_run: false`.
- **Extracting/Splitting**: MUST run `gitnexus_context({name: "target"})` to see all incoming/outgoing refs, then `gitnexus_impact({target: "target", direction: "upstream"})` to find all external callers before moving code.
- After any refactor: run `gitnexus_detect_changes({scope: "all"})` to verify only expected files changed.

## Never Do

- NEVER edit a function, class, or method without first running `gitnexus_impact` on it.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis.
- NEVER rename symbols with find-and-replace — use `gitnexus_rename` which understands the call graph.
- NEVER commit changes without running `gitnexus_detect_changes()` to check affected scope.

## Tools Quick Reference

| Tool | When to use | Command |
|------|-------------|---------|
| `query` | Find code by concept | `gitnexus_query({query: "auth validation"})` |
| `context` | 360-degree view of one symbol | `gitnexus_context({name: "validateUser"})` |
| `impact` | Blast radius before editing | `gitnexus_impact({target: "X", direction: "upstream"})` |
| `detect_changes` | Pre-commit scope check | `gitnexus_detect_changes({scope: "staged"})` |
| `rename` | Safe multi-file rename | `gitnexus_rename({symbol_name: "old", new_name: "new", dry_run: true})` |
| `cypher` | Custom graph queries | `gitnexus_cypher({query: "MATCH ..."})` |

## Impact Risk Levels

| Depth | Meaning | Action |
|-------|---------|--------|
| d=1 | WILL BREAK — direct callers/importers | MUST update these |
| d=2 | LIKELY AFFECTED — indirect deps | Should test |
| d=3 | MAY NEED TESTING — transitive | Test if critical path |

## Resources

| Resource | Use for |
|----------|---------|
| `gitnexus://repo/damascus-v1/context` | Codebase overview, check index freshness |
| `gitnexus://repo/damascus-v1/clusters` | All functional areas |
| `gitnexus://repo/damascus-v1/processes` | All execution flows |
| `gitnexus://repo/damascus-v1/process/{name}` | Step-by-step execution trace |

## Self-Check Before Finishing

Before completing any code modification task, verify:
1. `gitnexus_impact` was run for all modified symbols
2. No HIGH/CRITICAL risk warnings were ignored
3. `gitnexus_detect_changes()` confirms changes match expected scope
4. All d=1 (WILL BREAK) dependents were updated

## Keeping the Index Fresh

After committing code changes, the GitNexus index becomes stale. Re-run analyze to update it:

```bash
npx gitnexus analyze
```

If the index previously included embeddings, preserve them by adding `--embeddings`:

```bash
npx gitnexus analyze --embeddings
```

To check whether embeddings exist, inspect `.gitnexus/meta.json` — the `stats.embeddings` field shows the count (0 means no embeddings). **Running analyze without `--embeddings` will delete any previously generated embeddings.**

> Claude Code users: A PostToolUse hook handles this automatically after `git commit` and `git merge`.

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
