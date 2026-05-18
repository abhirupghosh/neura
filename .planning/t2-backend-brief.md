# T2 Backend Dispatch Brief (queued, fires when T1 completes)

## Worktree

`/home/abhirup/code/neura/.worktrees/agent-workbench` on branch `feat/agent-workbench`. Always `cd` in first — branch-protection hook blocks edits if cwd is on `main`.

Read `.planning/agent-workbench-plan.md` and `docs/decisions/0001-agent-workbench-mcp.md` for full context.

## Scope

T2 covers four things:

1. **Promote shared auth** out of `src/neura/design_system/mcp_server.py` into a new module `src/neura/server/mcp_auth.py`. Both new MCP servers + the existing design-system server import from it.
2. **Build `/mcp/pr-evidence`** (7 tools) in `src/neura/agent_workbench/evidence_mcp.py`.
3. **Build `/mcp/agent-memory`** (6 tools) in `src/neura/agent_workbench/memory_mcp.py`.
4. **Wire both into `src/neura/main.py`** and add a `/setup` public guide for each.

## 1. Auth promotion (refactor, no behavior change)

Move these symbols from `src/neura/design_system/mcp_server.py` to a NEW shared module `src/neura/server/mcp_auth.py`:

- Class `BearerAuthASGIMiddleware` (line ~2964 in mcp_server.py)
- Function `_classify_bearer` (line ~3054) — rename to `classify_bearer` (drop underscore — it's public now)
- Function `_authorize_write_or_raise` (line ~413) — rename to `authorize_write_or_raise`
- Class `MCPToolError` (line ~316) plus its `to_payload()` method
- Function `_instrumented` (line ~538) — rename to `instrumented`
- `_AuthOutcome` enum, `_ALLOWED_HOSTS_DEFAULT` constant, related private helpers used by the above
- The `_writer_error_to_tool_error` helper if it's used by both

In `design_system/mcp_server.py`, replace the original definitions with imports from `neura.server.mcp_auth`. Run the entire design-system test suite to confirm zero behavior drift: `uv run pytest tests/design_system tests/test_design_system_mcp*.py -x`.

**Critical**: do NOT change semantics. The promotion is mechanical. If the existing code references `Settings.API_AUTH_TOKEN`, the promoted module should too.

## 2. Storage facade

Create `src/neura/agent_workbench/storage.py`:

```python
class AgentWorkbenchStorage:
    """Wraps neura.storage.s3.S3Storage with the agent-workbench key template + sanitization."""

    def __init__(self, s3: S3Storage, max_bytes: int) -> None: ...

    def _build_key(self, repo: str, pr_number: int, agent_id: str, kind: str, filename: str) -> str:
        # agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{sanitized_filename}
        # sanitize: strip "..", collapse to [A-Za-z0-9._-], cap 200 chars
        # repo is allowed to keep "/" (R2 treats it as a delimiter)
        ...

    async def upload_base64(
        self, *, repo, pr_number, agent_id, kind, filename, content_b64, content_type, public,
    ) -> StoredObject:
        # decode b64; validate len <= max_bytes (raise MCPToolError client:payload_too_large)
        # sha256, put_object, return StoredObject
        ...

    async def presign_get(self, key: str, ttl_seconds: int) -> str: ...
    async def delete(self, key: str) -> bool: ...
```

Use `MCPToolError` (now in `neura.server.mcp_auth`) for all client-facing errors.

## 3. evidence_mcp.py — `/mcp/pr-evidence` (7 tools)

Mirror the design-system pattern exactly. Build a `FastMCP("neura-pr-evidence")`, register tools below, mount `streamable_http_app()` behind `BearerAuthASGIMiddleware`, add `/health` + `/ready` + `/setup`. Wire `mcp.session_manager.run()` in startup/shutdown lifespan hooks (the "Task group is not initialized" lesson — DO NOT skip).

Tool surface (full args + auth tier in `.planning/agent-workbench-plan.md` §4):

| Tool | Auth | Notes |
|---|---|---|
| `link_pr_ticket` | write | UPSERT via `PRLinkRepo.upsert` |
| `unlink_pr_ticket` | write | `PRLinkRepo.delete` |
| `get_pr_context` | read | bundle pr_link + counts + recent 5 of each; for SessionStart hooks |
| `upload_evidence` | write | `AgentWorkbenchStorage.upload_base64` + `PREvidenceRepo.insert` |
| `list_evidence` | read | filter + paginate via `PREvidenceRepo.list` |
| `get_evidence` | read | row + presigned GET URL when public_url is null |
| `delete_evidence` | write | DB delete + best-effort R2 delete |

Every tool: `@instrumented("tool_name")`, Pydantic `Field` validators on args, structured `MCPToolError` on errors.

Public function: `register_pr_evidence_mcp(app: FastAPI) -> FastMCP`.

## 4. memory_mcp.py — `/mcp/agent-memory` (6 tools)

Same pattern. Build a `FastMCP("neura-agent-memory")`.

| Tool | Auth | Notes |
|---|---|---|
| `record_learning` | write | `AgentLearningRepo.insert` |
| `search_learnings` | read | `AgentLearningRepo.search` — returns `ranked_by="ts_rank"` or `"recency"` |
| `list_learnings_for_pr` | read | `AgentLearningRepo.list_for_pr` |
| `get_learning` | read | 404 → `client:not_found` |
| `delete_learning` | write | hard delete |
| `tag_learning` | write | `AgentLearningRepo.update_tags` |

Public function: `register_agent_memory_mcp(app: FastAPI) -> FastMCP`.

## 5. Wire into main.py

Find `register_design_system_mcp(application)` in `src/neura/main.py`. Add immediately after:

```python
from neura.agent_workbench.evidence_mcp import register_pr_evidence_mcp
from neura.agent_workbench.memory_mcp import register_agent_memory_mcp
from neura.agent_workbench.pool import close_pool as close_agent_workbench_pool
# ...
register_pr_evidence_mcp(application)
register_agent_memory_mcp(application)
# ...
@application.on_event("shutdown")
async def _close_agent_workbench_pool_handler() -> None:
    await close_agent_workbench_pool()
```

## 6. /setup public guides

Write:
- `src/neura/agent_workbench/docs/pr_evidence_setup.md`
- `src/neura/agent_workbench/docs/agent_memory_setup.md`

Each guide:
- The endpoint URL (`POST https://api.neura.abhirupghosh.com/mcp/pr-evidence`).
- The bearer-token requirement (shared `API_AUTH_TOKEN` for reads; per-user for writes).
- A copy-paste `.claude.json` snippet for adding the MCP server to Claude Code locally.
- The full tool list with one-line descriptions.
- For pr-evidence: the 25 MB cap and the "compress MP4s with `ffmpeg -crf 28`" note.

Serve them via a `/mcp/{server}/setup` route that returns the markdown as plain text — mirror what design-system does (the `/mcp/design-system/setup` public URL).

## Quality gates

- `uv run ruff check src/neura/agent_workbench src/neura/server/mcp_auth.py src/neura/design_system/mcp_server.py src/neura/main.py`
- `uv run ruff format` on the same paths
- `uv run pytest tests/design_system tests/test_design_system_mcp*.py -x` — green (zero drift from auth promotion)
- `uv run python -c "from neura.agent_workbench.evidence_mcp import register_pr_evidence_mcp; from neura.agent_workbench.memory_mcp import register_agent_memory_mcp; print('ok')"` — `ok`
- Manual smoke: `infisical run -- uv run uvicorn neura.main:app --port 8000`, then `curl http://localhost:8000/mcp/pr-evidence/ready` returns 200 with bearer auth.

## Commits (two phases)

1. `refactor(mcp-auth): promote bearer middleware to shared module [NEURA-535]`
2. `feat(agent-workbench): pr-evidence + agent-memory MCP servers [NEURA-535]`

Workflow skill conventions; Co-Authored-By footer; no push.

## Report back

200-word summary: files added/modified, tool counts, gate results, any deviation from the plan. If the design-system test suite shows ANY drift after auth promotion, STOP and report rather than working around it.
