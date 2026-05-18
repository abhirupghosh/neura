# Agent Workbench — Implementation Plan

> Two new FastMCP servers in Neura: `/mcp/pr-evidence` and `/mcp/agent-memory`.
> Goal: let coding agents (Claude Code, Codex, etc.) link Linear tickets, upload
> screenshots/videos to Cloudflare R2, and record/search per-PR learnings.

## Hard constraints

- **Postgres**, not MySQL (MySQL deprecation is a separate epic).
- **Base64 uploads only** through MCP tools (no presigned PUTs).
- **R2 storage**, one bucket, keys `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`.
- **Two separate MCP servers**, mounted alongside `/mcp/design-system`.
- Bearer-auth pattern must match `/mcp/design-system`: shared `API_AUTH_TOKEN` for reads, per-user tokens for writes.
- All new code under `src/neura/agent_workbench/` — no touch to MySQL repositories.

## 1. Postgres Schema

**Schema:** `agent_workbench` (isolated from `design_system` tables in the same Postgres DB).

**DSN reuse:** Same `DESIGN_SYSTEM_DATABASE_URL` Postgres instance, but introduce
`AGENT_WORKBENCH_DATABASE_URL` that defaults to `DESIGN_SYSTEM_DATABASE_URL` if unset.

**Pool:** New module-local pool in `src/neura/agent_workbench/pool.py` (1:1 mirror of
`design_system/pool.py` — `get_pool`, `close_pool`, `pool_status`, JSON codec registration).

**Migrations:** `src/neura/agent_workbench/migrations/001_init.sql` + tiny `runner.py` that
applies SQL files in alphanumeric order, recording applied versions in
`agent_workbench.schema_migrations(version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ)`.

### DDL — `001_init.sql`

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS agent_workbench;
SET search_path TO agent_workbench, public;

CREATE TABLE pr_link (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    linear_ticket_id TEXT,
    title           TEXT,
    branch          TEXT,
    base_branch     TEXT DEFAULT 'main',
    pr_url          TEXT,
    pr_state        TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (repo, pr_number)
);
CREATE INDEX idx_pr_link_repo_pr      ON pr_link(repo, pr_number);
CREATE INDEX idx_pr_link_linear       ON pr_link(linear_ticket_id) WHERE linear_ticket_id IS NOT NULL;

CREATE TABLE pr_evidence (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('screenshot','video','log','json','html','other')),
    title           TEXT,
    description     TEXT,
    filename        TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    size_bytes      BIGINT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    r2_key          TEXT NOT NULL UNIQUE,
    public_url      TEXT,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_pr_evidence_repo_pr      ON pr_evidence(repo, pr_number, created_at DESC);
CREATE INDEX idx_pr_evidence_agent        ON pr_evidence(agent_id);
CREATE INDEX idx_pr_evidence_kind         ON pr_evidence(kind);
CREATE INDEX idx_pr_evidence_tags         ON pr_evidence USING GIN (tags);

CREATE TABLE agent_learning (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN (
                      'root_cause','pattern','surprise','gotcha','decision','reference'
                    )),
    title           TEXT NOT NULL,
    content         TEXT NOT NULL,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    severity        TEXT CHECK (severity IN ('info','warn','blocker')) DEFAULT 'info',
    related_evidence_ids UUID[] NOT NULL DEFAULT '{}',
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    search_tsv      TSVECTOR
                    GENERATED ALWAYS AS (
                      setweight(to_tsvector('english', coalesce(title,'')), 'A') ||
                      setweight(to_tsvector('english', coalesce(content,'')), 'B')
                    ) STORED,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_agent_learning_repo_pr    ON agent_learning(repo, pr_number, created_at DESC);
CREATE INDEX idx_agent_learning_agent      ON agent_learning(agent_id);
CREATE INDEX idx_agent_learning_kind       ON agent_learning(kind);
CREATE INDEX idx_agent_learning_tags_gin   ON agent_learning USING GIN (tags);
CREATE INDEX idx_agent_learning_search_gin ON agent_learning USING GIN (search_tsv);

CREATE OR REPLACE FUNCTION agent_workbench.touch_updated_at() RETURNS TRIGGER AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END $$ LANGUAGE plpgsql;
CREATE TRIGGER trg_pr_link_touch BEFORE UPDATE ON pr_link
  FOR EACH ROW EXECUTE FUNCTION agent_workbench.touch_updated_at();
CREATE TRIGGER trg_agent_learning_touch BEFORE UPDATE ON agent_learning
  FOR EACH ROW EXECUTE FUNCTION agent_workbench.touch_updated_at();
```

**Decisions:**
- Tags as TEXT[] with GIN (fast `&&` and `@>`).
- Full-text via STORED generated tsvector + GIN, weighted A/B.
- No materialized views in v1.
- pr_link is NOT a hard FK target — evidence/learnings can be recorded before linking.
- pgcrypto for gen_random_uuid().

## 2. R2 / Storage Plan

**Port verbatim:** `.worktrees/design-fixes/src/neura/storage/s3.py` -> `src/neura/storage/s3.py`.
R2 is S3v4-compatible (force_path_style=True, signature_version=s3v4).

**Add to `src/neura/config.py` Settings:**

```python
R2_ACCESS_KEY_ID: str = ""
R2_SECRET_ACCESS_KEY: str = ""
R2_BUCKET: str = "neura-agent-workbench"
R2_ENDPOINT_URL: str = ""
R2_PUBLIC_BASE_URL: str = ""
R2_REGION: str = "auto"
R2_PUBLIC_BY_DEFAULT: bool = False
AGENT_WORKBENCH_DATABASE_URL: str = ""
AGENT_WORKBENCH_MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024
AGENT_WORKBENCH_MCP_ALLOWED_HOSTS: str = (
    "api.neura.abhirupghosh.com,"
    "neura-api.up.railway.app,"
    "127.0.0.1:*,localhost:*,[::1]:*"
)
```

**Secrets:** Infisical prod env. Required: R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_ENDPOINT_URL.

**Bucket:** ONE bucket `neura-agent-workbench`, all keys prefixed `agents/`.
Full key: `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`.
filename sanitized to `[A-Za-z0-9._-]`, no `..`, max 200 chars.

**Size ceiling:** 25 MB decoded. Tool validates byte length pre-R2.

**Private reads:** When public=False, public_url stays NULL. `get_evidence` returns
a short-lived presigned GET URL (read-only — does not violate no-presigned-upload).

## 3. MCP Server Module Layout

```
src/neura/agent_workbench/
  __init__.py
  config.py             # AgentWorkbenchSettings
  pool.py               # asyncpg pool (copy of design_system/pool.py)
  models.py             # Pydantic: PRLink, PREvidence, AgentLearning + Input shapes
  storage.py            # AgentWorkbenchStorage wrapping neura.storage.s3.S3Storage
  repositories.py       # PRLinkRepo, PREvidenceRepo, AgentLearningRepo
  migrations/
    __init__.py
    runner.py
    001_init.sql
  auth.py               # re-export from neura.server.mcp_auth
  evidence_mcp.py       # FastMCP + register_pr_evidence_mcp
  memory_mcp.py         # FastMCP + register_agent_memory_mcp
  router.py             # reserved
  docs/
    pr_evidence_setup.md
    agent_memory_setup.md
```

**Auth promotion:** Move BearerAuthASGIMiddleware, _classify_bearer,
authorize_write_or_raise, MCPToolError, _instrumented, current_scope_auth from
`neura.design_system.mcp_server` -> shared `src/neura/server/mcp_auth.py`.
Update design_system/mcp_server.py imports — no behavior change.

**Mount in `src/neura/main.py`:** register_pr_evidence_mcp + register_agent_memory_mcp
after register_design_system_mcp. Add shutdown hook for pool close.

Each register_*_mcp mirrors design-system pattern: FastMCP build, mount
streamable_http_app() behind BearerAuthASGIMiddleware, /health + /ready + /setup
routes, session-manager lifespan hooks (DO NOT skip — "Task group is not initialized" lesson).

## 4. Tool Surfaces

### `/mcp/pr-evidence`

- `link_pr_ticket(repo, pr_number, linear_ticket_id?, title?, branch?, base_branch="main", pr_url?, pr_state?, metadata={})` -> PRLink — write
- `unlink_pr_ticket(repo, pr_number)` -> {deleted} — write
- `get_pr_context(repo, pr_number)` -> {pr_link?, evidence_count, learning_count, recent_evidence[..5], recent_learnings[..5]} — read
- `upload_evidence(repo, pr_number, agent_id, kind, filename, content_base64, content_type, title?, description?, tags=[], metadata={}, public=False)` -> PREvidence — write
- `list_evidence(repo, pr_number, kind?, agent_id?, tags_any=[], limit=50, offset=0)` -> {items,total,next_offset} — read
- `get_evidence(evidence_id, presign_seconds=600)` -> PREvidence + presigned_url — read
- `delete_evidence(evidence_id, delete_r2_object=True)` -> {deleted, r2_deleted} — write

### `/mcp/agent-memory`

- `record_learning(repo, pr_number?, agent_id, kind, title, content, tags=[], severity=info, related_evidence_ids=[], metadata={})` -> AgentLearning — write
- `search_learnings(query?, repo?, pr_number?, tags_any=[], tags_all=[], agent_id?, kind?, since?, limit=25, offset=0)` -> {items,total,next_offset,ranked_by} — read
- `list_learnings_for_pr(repo, pr_number, kind?, limit=50, offset=0)` -> {items,total,next_offset} — read
- `get_learning(learning_id)` -> AgentLearning — read
- `delete_learning(learning_id)` -> {deleted} — write
- `tag_learning(learning_id, add_tags=[], remove_tags=[])` -> AgentLearning — write

Conventions for all tools: bearer middleware (shared or per-user), writes call
authorize_write_or_raise(), structured errors via MCPToolError, UUIDs as strings,
ISO 8601 timestamps.

## 5. Implementation Order

T0 — infrastructure (PARALLEL with T1)
  - Add R2_* + AGENT_WORKBENCH_* keys to src/neura/config.py
  - Add aioboto3 to pyproject.toml
  - Port .worktrees/design-fixes/src/neura/storage/s3.py -> src/neura/storage/s3.py
  - Update .env.example
  - (Manual) Provision R2 bucket + Infisical secrets

T1 — database (PARALLEL with T0)
  - migrations/001_init.sql + runner.py
  - pool.py, config.py, models.py
  - repositories.py (PRLinkRepo, PREvidenceRepo, AgentLearningRepo)
  - Apply migration in dev Postgres

T2 — backend (depends on T0 + T1)
  - Promote auth bits -> src/neura/server/mcp_auth.py
  - storage.py (key template + sanitization)
  - evidence_mcp.py (7 tools)
  - memory_mcp.py (6 tools)
  - Wire into src/neura/main.py + shutdown hooks
  - /setup public docs

T3 — backend-testing (depends on T2)
  - test_repositories.py
  - test_storage.py (mock aioboto3)
  - test_evidence_mcp.py (7 tools)
  - test_memory_mcp.py (6 tools, tsvector assertions)
  - test_auth.py (shared-read OK, shared-write 403, per-user OK)
  - test_size_caps.py (25MB boundary, 413, malformed b64)

T4 — infrastructure deploy
  - Confirm Infisical prod has R2_* values
  - Railway env synced
  - Smoke /ready endpoints

## 6. Open Questions

None — all architectural forks decided.
