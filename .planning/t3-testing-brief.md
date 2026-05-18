# T3 Backend-Testing Dispatch Brief (queued, fires when T2 completes)

## Worktree

`/home/abhirup/code/neura/.worktrees/agent-workbench` on branch `feat/agent-workbench`. Always `cd` in first.

## Context to read

- `.planning/agent-workbench-plan.md` — architecture
- `.planning/t2-backend-brief.md` — what T2 built
- `src/neura/agent_workbench/repositories.py`, `models.py`, `storage.py`, `evidence_mcp.py`, `memory_mcp.py` — the surfaces under test
- `tests/design_system/test_mcp_server.py`, `test_mcp_writes.py`, `test_mcp_e2e_dual_user.py` — pattern to mirror (FastMCP TestClient, bearer auth, fake pool fixtures)
- `tests/design_system/test_block_code_repo.py` — repo unit test pattern

## What to deliver

Create `tests/agent_workbench/` with these files (mirroring `tests/design_system/` conventions):

### `tests/agent_workbench/__init__.py`
Empty.

### `tests/agent_workbench/conftest.py`
- Async fixture `pg_pool` that connects to the local Postgres via `AGENT_WORKBENCH_DATABASE_URL` (fallback `DESIGN_SYSTEM_DATABASE_URL`), applies migrations once per session, and truncates `agent_workbench.*` tables between tests.
- Async fixture `r2_storage_mock` — a fake `S3Storage` that records `put_object`/`get_object`/`delete_object`/`generate_presigned_url` calls in-memory; returns a deterministic key + sha256 + sentinel presigned URL.
- Bearer-token fixtures: `shared_token` (reads), `user_token` (writes). Mirror what `test_mcp_e2e_dual_user.py` does.
- FastMCP TestClient fixtures: `evidence_client`, `memory_client` built against the mounted servers in `neura.main.app`.

### `tests/agent_workbench/test_repositories.py`
Pure asyncpg integration tests against a live Postgres. Per repo:

**`PRLinkRepo`:**
- `upsert` inserts when missing
- `upsert` updates when (repo, pr_number) exists, returns updated row
- `get` returns `None` for missing
- `delete` returns `False` for missing, `True` after a successful delete
- `list_for_linear_ticket` returns only rows with that ticket

**`PREvidenceRepo`:**
- `insert` returns the row with `id`, `r2_key`, `created_at` populated
- `get(id)` round-trip
- `list` paginates: `total` from `COUNT(*) OVER ()` matches; `next_offset` is None on the last page
- `list` filters: `kind`, `agent_id`, `tags_any` (all three independently and combined)
- `delete` returns the row before deletion (so caller can purge R2)

**`AgentLearningRepo`:**
- `insert` populates `search_tsv` (verify via `SELECT search_tsv IS NOT NULL`)
- `search` with `query="auth webhook"` ranks more relevant rows higher (insert two rows, assert order)
- `search` returns `ranked_by="ts_rank"` when query is set, `"recency"` otherwise
- `search` with `tags_any=["webhook"]` filters; with `tags_all=["webhook","auth"]` is stricter
- `update_tags(add_tags, remove_tags)` is idempotent (add same tag twice = one entry, dedup via `array_agg(DISTINCT)`)
- `list_for_pr` honors `repo` + `pr_number` + `kind` filters

### `tests/agent_workbench/test_storage.py`
Unit tests against `AgentWorkbenchStorage` with the fake `S3Storage`:
- `_build_key` matches the expected template
- Filename sanitization: `../etc/passwd` → `etcpasswd`, `weird chars!@#.png` → `weird_chars.png` (or whatever your sanitizer produces — assert the SAFE charset only), >200 chars truncated
- Repo segment keeps `/` (e.g. `abhirupghosh/neura`)
- `upload_base64` over 25 MB raises `MCPToolError` `client:payload_too_large` BEFORE calling `put_object`
- `upload_base64` decodes correctly, computes sha256, calls `put_object` once with content-type
- `upload_base64` with `public=True` and `R2_PUBLIC_BASE_URL` set returns `StoredObject.public_url`
- `upload_base64` with `public=False` returns `public_url=None`
- `presign_get` calls the underlying client with the requested TTL clamped to `[60, 3600]`
- `delete` returns `True`/`False` based on the underlying client response; never raises

### `tests/agent_workbench/test_auth.py`
Auth tiers (the promoted middleware behavior):
- No bearer → 401 on any route under `/mcp/pr-evidence` and `/mcp/agent-memory`
- Shared `API_AUTH_TOKEN` → reads succeed, writes return `MCPToolError` `client:write_requires_user_token`
- Per-user token → reads + writes succeed
- Malformed bearer → 401 with specific error code
- `/setup` and `/health` are public (no auth required) — mirror design-system

### `tests/agent_workbench/test_evidence_mcp.py`
All 7 tools via FastMCP TestClient. Use `r2_storage_mock` for upload paths.
- `link_pr_ticket` happy path + upsert idempotency
- `link_pr_ticket` validates repo format (`owner/name`) — invalid → `MCPToolError` `client:validation_error`
- `unlink_pr_ticket` returns `{deleted: false}` when missing
- `get_pr_context` returns `pr_link=None` when no link; includes recent 5 evidence + 5 learnings when present
- `upload_evidence` happy path: returns `PREvidence` with `r2_key`, `size_bytes`, `checksum_sha256`, `public_url=None`
- `upload_evidence` 25 MB boundary: exactly 25 MB succeeds, 25 MB + 1 byte fails with `client:payload_too_large`
- `upload_evidence` malformed base64 → `client:validation_error`
- `list_evidence` pagination + filter (kind, agent_id, tags_any)
- `get_evidence` returns `presigned_url` when `public_url IS NULL`; not when public
- `delete_evidence` removes row AND calls `r2_storage_mock.delete_object` once
- `delete_evidence` with `delete_r2_object=False` does NOT call R2 delete

### `tests/agent_workbench/test_memory_mcp.py`
All 6 tools.
- `record_learning` happy path; validators for `kind`, `severity`, content length
- `record_learning` with `pr_number=None` succeeds (cross-PR learning)
- `search_learnings` with `query` → `ranked_by="ts_rank"`; without → `"recency"`
- `search_learnings` with `tags_any` + `tags_all` (independently and combined)
- `search_learnings` `since` filter
- `list_learnings_for_pr` honors `kind` filter
- `get_learning` 404 path → `client:not_found`
- `delete_learning` happy path
- `tag_learning` add + remove, idempotent

### `tests/agent_workbench/test_size_caps.py`
Edge cases for the upload boundary:
- Exactly `AGENT_WORKBENCH_MAX_UPLOAD_BYTES` succeeds
- `AGENT_WORKBENCH_MAX_UPLOAD_BYTES + 1` raises `client:payload_too_large`
- Base64 that decodes to bytes larger than cap: rejected pre-PUT (verify `put_object` NOT called)
- Empty `content_base64` → `client:validation_error`
- Non-UTF-8 base64 → `client:validation_error`

## Quality gates

- `uv run ruff check tests/agent_workbench` — clean
- `uv run ruff format tests/agent_workbench`
- `uv run pytest tests/agent_workbench -x -v` — green
- `uv run pytest tests/agent_workbench --cov=src/neura/agent_workbench --cov=src/neura/storage --cov=src/neura/server/mcp_auth --cov-report=term-missing` — coverage ≥ 90% on each of the three target modules
- `uv run pytest` (full suite) — no regression, no test_design_system_* failures

## Commit

Single phase: `test(agent-workbench): pytest coverage for MCP servers + storage + auth [NEURA-535]`. Conventions; Co-Authored-By; no push.

## Report back

200-word summary: number of tests added per file, coverage numbers for the three target modules, any flake or skipped test (with reason), gate results. If coverage falls short of 90% on any target module, list the missing branches.
