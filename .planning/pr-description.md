## Summary

Adds two new FastMCP servers that give coding agents (Claude Code, Codex, etc.) a canonical write-surface for PR-scoped state. Closes [NEURA-535](https://linear.app/platform/issue/NEURA-535).

- **`/mcp/pr-evidence`** — link a `(repo, PR#)` to a Linear ticket and upload artifacts (screenshots, MP4s, logs) to Cloudflare R2 via base64. **7 tools**, 25 MB upload cap, private bucket with short-lived presigned GET reads.
- **`/mcp/agent-memory`** — record + search "learnings" (root_cause, pattern, surprise, gotcha, decision, reference) tied to `(repo, pr_number, agent_id)` with `TEXT[]` tags and a stored `tsvector` full-text index. **6 tools**, cross-PR search by tag + content.

Both servers mount alongside the existing `/mcp/design-system` and share its bearer-auth gate (shared `API_AUTH_TOKEN` for reads; per-user tokens for writes).

## Why

The bug journal at `.claude/bugs/JOURNAL.md` is local-only and per-machine; Linear comments hold prose but not binaries; cross-PR pattern search is currently impossible. The design-system MCP proved the pattern — give agents an authenticated, structured MCP write surface — for design data. We replicate it for PR workflow artifacts so an agent on PR #42 can:

1. Attach an e2e MP4 video as evidence linked to NEURA-535.
2. Record "the redis publish path needs `await` not `asyncio.create_task` — discovered during this PR" as a `gotcha` learning.
3. At the next PR's SessionStart, search prior `gotcha` learnings tagged `redis` and avoid the same trap.

ADR with full rationale: `docs/decisions/0001-agent-workbench-mcp.md`.

## Architecture

- **Storage:** new `agent_workbench` schema in the existing design-system Postgres instance. Tables: `pr_link`, `pr_evidence`, `agent_learning`. Isolated asyncpg pool with `AGENT_WORKBENCH_DATABASE_URL` → `DESIGN_SYSTEM_DATABASE_URL` fallback.
- **R2:** single bucket `neura-agent-workbench`, keys `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`. The S3 helper ported verbatim from the design-fixes sibling worktree (aioboto3, R2 is S3v4-compatible).
- **Auth refactor:** `BearerAuthASGIMiddleware`, `authorize_write_or_raise`, `MCPToolError`, `instrumented`, `classify_bearer` extracted out of `design_system/mcp_server.py` into a new shared `src/neura/server/mcp_auth.py`. The design-system MCP keeps the same behavior — its imports just point at the shared module now.
- **Full-text search:** stored `tsvector` generated column on `agent_learning`, weighted A (title) + B (content), with a GIN index. Tag filtering via `TEXT[]` + GIN (`&&` any-of, `@>` all-of).
- **No embeddings in v1** — re-evaluate when we have measurable recall problems.

## Out of scope (separate tickets)

- [NEURA-536](https://linear.app/platform/issue/NEURA-536) — `/pr-learn`, `/pr-evidence`, `/pr-context` slash commands in agent-skills.
- [NEURA-537](https://linear.app/platform/issue/NEURA-537) — Epic: MySQL → Postgres deprecation. This PR keeps both alive; the new tables go to Postgres only.
- Frontend UI for browsing evidence.

## Test plan

- [ ] `uv run ruff check src/neura tests/agent_workbench` — clean
- [ ] `uv run pytest tests/agent_workbench -v` — green, ≥ 90 % coverage on `agent_workbench/`, `storage/`, `server/mcp_auth.py`
- [ ] `uv run pytest tests/design_system tests/test_design_system_mcp*.py -x` — green (zero drift from auth promotion)
- [ ] `uv run pytest` (full suite) — green
- [ ] Local smoke: `infisical run -- uv run uvicorn neura.main:app --port 8000` →
  - `curl -H "Authorization: Bearer $API_AUTH_TOKEN" :8000/mcp/pr-evidence/ready` returns 200
  - `curl -H "Authorization: Bearer $API_AUTH_TOKEN" :8000/mcp/agent-memory/ready` returns 200
  - `curl :8000/mcp/pr-evidence/setup` returns the public markdown guide
- [ ] Manual MCP call (Claude Code config): `link_pr_ticket(repo="abhirupghosh/neura", pr_number=<this PR>, linear_ticket_id="NEURA-535")` → row appears in `agent_workbench.pr_link`
- [ ] Manual MCP call: `upload_evidence(...)` with a 1 MB PNG → row appears in `agent_workbench.pr_evidence`, R2 object present at the templated key
- [ ] Manual MCP call: `record_learning(...)` then `search_learnings(query="auth")` → ranks correctly
- [ ] 25 MB boundary: a 26 MB base64 payload returns `client:payload_too_large`

## Post-merge ops

1. Provision the R2 bucket `neura-agent-workbench` in Cloudflare (one-time; see `docs/ops/agent-workbench-r2-setup.md`).
2. Add `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT_URL` (and optional `R2_PUBLIC_BASE_URL`) to Infisical `prod` env.
3. Run the migration in prod Postgres: `infisical run -- uv run python -m neura.agent_workbench.migrations.runner` (or wait for the next app boot — migrations apply at startup if you've wired that hook).
4. Verify `https://api.neura.abhirupghosh.com/mcp/pr-evidence/ready` and `/mcp/agent-memory/ready` both return 200.
5. Unblock [NEURA-536](https://linear.app/platform/issue/NEURA-536) to add slash commands in agent-skills.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
