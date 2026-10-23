"""Shared fixtures for the consolidated workbench test suite (NEURA-619).

Two layers of fixtures:

1. **Live Postgres pool** (``pg_pool``) for integration tests. Connects
   to whatever ``AGENT_WORKBENCH_TEST_DATABASE_URL`` /
   ``AGENT_ORCHESTRATOR_TEST_DATABASE_URL`` /
   ``AGENT_WORKBENCH_DATABASE_URL`` /
   ``DESIGN_SYSTEM_DATABASE_URL`` resolves to (or skips with a clear
   message when nothing is configured). The fixture bootstraps both the
   legacy schemas (so the new server can read claim/progress rows
   through the existing legacy repos) AND the new unified tables.
2. **Auth-scope shims** — borrowed from the agent-workbench conftest
   for symmetry with the existing test suite.

Tests run with the same per-test pool lifecycle as the legacy suites:
truncate before AND after each test so a crashed test cannot leak.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

from neura.agent_workbench.config import get_agent_workbench_settings
from neura.config import get_settings
from neura.server import mcp_auth
from neura.storage.s3 import StoredObject


def _resolve_test_dsn() -> str | None:
    # No DATABASE_URL fallback here on purpose — CI exports it for the
    # app suites, and running these fixtures there pollutes the database
    # the "Verify Alembic migrations" CI step needs pristine (see
    # tests/agent_workbench/conftest.py). Opt in explicitly.
    from neura.agent_workbench.config import _coerce_to_asyncpg

    for key in (
        "AGENT_WORKBENCH_TEST_DATABASE_URL",
        "AGENT_ORCHESTRATOR_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_DATABASE_URL",
    ):
        v = os.environ.get(key)
        if v:
            return _coerce_to_asyncpg(v)
    return None


_DSN = _resolve_test_dsn()


requires_pg = pytest.mark.skipif(
    _DSN is None,
    reason=(
        "Workbench integration tests require a Postgres DSN. "
        "Set AGENT_WORKBENCH_TEST_DATABASE_URL or one of the documented "
        "fallbacks to opt in."
    ),
)


# Truncate set covers both legacy and new tables -- the new MCP server
# reuses the legacy claim/progress/question/evidence rows.
_LEGACY_ORCH_TABLES = (
    "agent_orchestrator.ticket_learning",
    "agent_orchestrator.ticket_question",
    "agent_orchestrator.ticket_progress",
    "agent_orchestrator.ticket_repos",
    "agent_orchestrator.ticket_claim",
)
_LEGACY_WB_TABLES = (
    "agent_workbench.pr_link",
    "agent_workbench.pr_evidence",
    "agent_workbench.agent_learning",
)
_NEW_TABLES = (
    "agent_workbench.learning",
    "agent_workbench.link",
    "agent_workbench.evidence",
    "agent_workbench.evidence_link",
    "agent_workbench.evidence_github_comment",
)
_ALL_TABLES = _LEGACY_ORCH_TABLES + _LEGACY_WB_TABLES + _NEW_TABLES


# Inlined DDL for the legacy orchestrator schema -- same as the
# agent_orchestrator conftest. Mirrors migration 037.
_ORCH_BOOTSTRAP = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS agent_orchestrator;

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_claim (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID,
    ticket_id     TEXT NOT NULL,
    claim_token         UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    claimed_by_user_id  UUID NOT NULL,
    claimed_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_heartbeat_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_at         TIMESTAMPTZ,
    released_reason     TEXT,
    claim_ttl_seconds   INTEGER NOT NULL DEFAULT 1800,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ticket_claim_active
    ON agent_orchestrator.ticket_claim (ticket_id)
    WHERE released_at IS NULL;

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_repos (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   TEXT NOT NULL,
    repo_full_name    TEXT NOT NULL,
    added_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    added_by_user_id  UUID,
    CONSTRAINT uq_ticket_repos_issue_repo UNIQUE (ticket_id, repo_full_name)
);

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_progress (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_token         UUID REFERENCES agent_orchestrator.ticket_claim(claim_token)
                          ON DELETE SET NULL,
    ticket_id     TEXT NOT NULL,
    agent_user_id       UUID NOT NULL,
    summary             TEXT NOT NULL,
    details             TEXT,
    evidence_refs       JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    slack_thread_ts     TEXT,
    slack_channel       TEXT,
    linear_comment_id   TEXT,
    mirrored_to_linear  BOOLEAN NOT NULL DEFAULT false,
    mirrored_to_slack   BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_question (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    question_id           UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    claim_token           UUID REFERENCES agent_orchestrator.ticket_claim(claim_token)
                            ON DELETE SET NULL,
    ticket_id       TEXT NOT NULL,
    asker_user_id         UUID NOT NULL,
    prompt                TEXT NOT NULL,
    options               JSONB,
    slack_message_ts      TEXT,
    answered_at           TIMESTAMPTZ,
    answer                TEXT,
    answered_by_user_id   UUID,
    released_at           TIMESTAMPTZ,
    released_reason       TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_learning (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   TEXT NOT NULL,
    agent_user_id     UUID NOT NULL,
    kind              TEXT NOT NULL,
    severity          TEXT NOT NULL DEFAULT 'info',
    title             TEXT,
    body              TEXT NOT NULL,
    tags              TEXT[] NOT NULL DEFAULT '{}'::text[],
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


# Inlined DDL for the new unified tables -- mirror of Alembic 044.
_NEW_BOOTSTRAP = """
CREATE SCHEMA IF NOT EXISTS agent_workbench;

CREATE TABLE IF NOT EXISTS agent_workbench.learning (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    linear_issue_id      TEXT,
    repo                 TEXT,
    pr_number            INTEGER,
    agent_id             TEXT NOT NULL,
    kind                 TEXT NOT NULL,
    severity             TEXT NOT NULL DEFAULT 'info',
    title                TEXT,
    body                 TEXT NOT NULL,
    tags                 TEXT[] NOT NULL DEFAULT '{}'::text[],
    related_evidence_ids UUID[] NOT NULL DEFAULT '{}'::uuid[],
    metadata             JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by           TEXT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    search_tsv           TSVECTOR GENERATED ALWAYS AS (
                           setweight(to_tsvector('english', coalesce(title,'')), 'A') ||
                           setweight(to_tsvector('english', coalesce(body,'')), 'B')
                         ) STORED,
    CONSTRAINT ck_learning_scope CHECK (
        linear_issue_id IS NOT NULL OR repo IS NOT NULL
    )
);
CREATE INDEX IF NOT EXISTS idx_learning_tsv
    ON agent_workbench.learning USING GIN (search_tsv);
CREATE INDEX IF NOT EXISTS idx_learning_tags
    ON agent_workbench.learning USING GIN (tags);

CREATE TABLE IF NOT EXISTS agent_workbench.link (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    linear_issue_id   TEXT NOT NULL,
    repo              TEXT NOT NULL,
    pr_number         INTEGER,
    title             TEXT,
    branch            TEXT,
    base_branch       TEXT DEFAULT 'main',
    pr_url            TEXT,
    pr_state          TEXT,
    metadata          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by        TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_link_ticket_repo
    ON agent_workbench.link (linear_issue_id, repo) WHERE pr_number IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_link_pr
    ON agent_workbench.link (repo, pr_number) WHERE pr_number IS NOT NULL;

CREATE TABLE IF NOT EXISTS agent_workbench.evidence (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'ready',
    title           TEXT,
    description     TEXT,
    filename        TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    size_bytes      BIGINT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    r2_key          TEXT NOT NULL UNIQUE,
    public_url      TEXT,
    tags            TEXT[] NOT NULL DEFAULT '{}'::text[],
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_evidence_agent
    ON agent_workbench.evidence (agent_id, created_at DESC);

CREATE TABLE IF NOT EXISTS agent_workbench.evidence_link (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evidence_id  UUID NOT NULL
                 REFERENCES agent_workbench.evidence(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,
    repo         TEXT NOT NULL,
    pr_number    INTEGER,
    issue_number INTEGER,
    branch       TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_link_github_pr
    ON agent_workbench.evidence_link (evidence_id, repo, pr_number)
    WHERE kind = 'github_pr';
CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_link_github_issue
    ON agent_workbench.evidence_link (evidence_id, repo, issue_number)
    WHERE kind = 'github_issue';
CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_link_github_branch
    ON agent_workbench.evidence_link (evidence_id, repo, branch)
    WHERE kind = 'github_branch';

CREATE TABLE IF NOT EXISTS agent_workbench.evidence_github_comment (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo              TEXT NOT NULL,
    target_kind       TEXT NOT NULL,
    pr_number         INTEGER,
    issue_number      INTEGER,
    github_comment_id TEXT,
    html_url          TEXT,
    last_error        TEXT,
    last_synced_at    TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_evidence_github_comment_kind CHECK (
        target_kind IN ('github_pr','github_issue')
    ),
    CONSTRAINT ck_evidence_github_comment_shape CHECK (
        (target_kind = 'github_pr'
            AND pr_number IS NOT NULL
            AND issue_number IS NULL)
        OR (target_kind = 'github_issue'
            AND issue_number IS NOT NULL
            AND pr_number IS NULL)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_github_comment_pr
    ON agent_workbench.evidence_github_comment (repo, pr_number)
    WHERE target_kind = 'github_pr';
CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_github_comment_issue
    ON agent_workbench.evidence_github_comment (repo, issue_number)
    WHERE target_kind = 'github_issue';
"""


# Inlined DDL for the legacy agent_workbench tables (pr_link / pr_evidence /
# agent_learning). The new MCP server reuses pr_evidence via the legacy
# repo, so the tests need them to exist alongside the new tables.
_LEGACY_WB_BOOTSTRAP = """
-- Bookkeeping table that the bespoke runner at
-- src/neura/agent_workbench/migrations/runner.py uses to track which
-- *.sql files have already been applied. We insert a row for
-- ``001_init`` after we hand-roll the equivalent CREATE TABLE
-- statements below so the legacy runner skips its own apply when
-- another test suite (e.g. tests/agent_workbench) reuses the same DB.
CREATE TABLE IF NOT EXISTS agent_workbench.schema_migrations (
    version    TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_workbench.pr_link (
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

CREATE TABLE IF NOT EXISTS agent_workbench.pr_evidence (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL,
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

CREATE TABLE IF NOT EXISTS agent_workbench.agent_learning (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL,
    title           TEXT NOT NULL,
    content         TEXT NOT NULL,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    severity        TEXT DEFAULT 'info',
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
"""


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Match the production pool's JSON codec registration."""
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )
    await conn.set_type_codec(
        "json",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


_SCHEMA_INSTALLED = False


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    get_settings.cache_clear()
    get_agent_workbench_settings.cache_clear()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("API_AUTH_TOKEN", "test-shared-token")
    yield
    get_settings.cache_clear()
    get_agent_workbench_settings.cache_clear()


@pytest_asyncio.fixture()
async def pg_pool() -> AsyncIterator[asyncpg.Pool]:
    """A per-test asyncpg pool against the configured test Postgres.

    Bootstraps every legacy and new table on first use; truncates them
    before AND after each test.
    """
    global _SCHEMA_INSTALLED
    if _DSN is None:
        pytest.skip("no Postgres DSN configured for workbench integration tests")

    pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=4, init=_register_codecs)
    try:
        if not _SCHEMA_INSTALLED:
            async with pool.acquire() as conn:
                await conn.execute(_ORCH_BOOTSTRAP)
                await conn.execute(_NEW_BOOTSTRAP)
                await conn.execute(_LEGACY_WB_BOOTSTRAP)
                await conn.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_github_comment_pr
                        ON agent_workbench.evidence_github_comment (repo, pr_number)
                        WHERE target_kind = 'github_pr';
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_github_comment_issue
                        ON agent_workbench.evidence_github_comment (repo, issue_number)
                        WHERE target_kind = 'github_issue';
                    """
                )
                # Mark the bespoke 001_init.sql as applied so a sibling
                # test suite reusing the same DB doesn't re-CREATE the
                # legacy agent_workbench tables.
                await conn.execute(
                    "INSERT INTO agent_workbench.schema_migrations (version) "
                    "VALUES ('001_init') ON CONFLICT (version) DO NOTHING"
                )
            _SCHEMA_INSTALLED = True
        async with pool.acquire() as conn:
            await conn.execute("TRUNCATE " + ", ".join(_ALL_TABLES) + " RESTART IDENTITY CASCADE")
        yield pool
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    "TRUNCATE " + ", ".join(_ALL_TABLES) + " RESTART IDENTITY CASCADE"
                )
        finally:
            await pool.close()


@pytest.fixture()
def patched_pools(monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool) -> asyncpg.Pool:
    """Wire both the orchestrator pool and the workbench pool to the live test pool.

    The new MCP server pulls claim/progress/question rows via the legacy
    orchestrator pool and learning/link/evidence via the workbench pool;
    in the test harness they're both the same DB.
    """
    from neura.agent_orchestrator import pool as orch_pool_module
    from neura.agent_workbench import pool as wb_pool_module
    from neura.workbench import workbench_mcp

    async def _fake_get_pool() -> Any:
        return pg_pool

    monkeypatch.setattr(workbench_mcp, "get_orchestrator_pool", _fake_get_pool)
    monkeypatch.setattr(workbench_mcp, "get_workbench_pool", _fake_get_pool)
    monkeypatch.setattr(orch_pool_module, "_pool", pg_pool)
    monkeypatch.setattr(wb_pool_module, "_pool", pg_pool)
    return pg_pool


class FakeS3Storage:
    def __init__(self, *, public_base_url: str = "https://r2-public.test") -> None:
        self._public_base = public_base_url
        self.upload_calls: list[dict[str, Any]] = []
        self.presign_calls: list[tuple[str, int]] = []
        self.presign_put_calls: list[tuple[str, int, str]] = []
        self.presign_put_exact_calls: list[tuple[str, int, str, int]] = []
        self.presign_post_calls: list[tuple[str, int, str, int]] = []
        self.delete_calls: list[str] = []
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}

    async def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
        public: bool,
    ) -> StoredObject:
        self.objects[storage_key] = data
        self.content_types[storage_key] = content_type
        self.upload_calls.append(
            {
                "storage_key": storage_key,
                "size": len(data),
                "content_type": content_type,
                "public": public,
            }
        )
        return StoredObject(
            storage_key=storage_key,
            size_bytes=len(data),
            checksum_sha256=hashlib.sha256(data).hexdigest(),
            content_type=content_type,
            public_url=f"{self._public_base}/{storage_key}" if public else None,
        )

    async def presign_get(self, storage_key: str, expires_in: int = 3600) -> str:
        self.presign_calls.append((storage_key, expires_in))
        return f"https://r2.test/presigned/{storage_key}?ttl={expires_in}"

    async def presign_put(
        self,
        storage_key: str,
        expires_in: int = 600,
        *,
        content_type: str = "application/octet-stream",
        max_bytes: int | None = None,
    ) -> str:
        del max_bytes
        self.presign_put_calls.append((storage_key, expires_in, content_type))
        return f"https://r2.test/put/{storage_key}?ttl={expires_in}"

    async def presign_put_exact(
        self,
        storage_key: str,
        expires_in: int,
        *,
        content_length: int,
        content_type: str = "application/octet-stream",
    ) -> str:
        self.presign_put_exact_calls.append((storage_key, expires_in, content_type, content_length))
        return f"https://r2.test/put/{storage_key}?ttl={expires_in}"

    async def presign_post(
        self,
        storage_key: str,
        expires_in: int = 600,
        *,
        content_type: str = "application/octet-stream",
        max_bytes: int,
    ) -> dict[str, Any]:
        self.presign_post_calls.append((storage_key, expires_in, content_type, max_bytes))
        return {
            "url": f"https://r2.test/post/{storage_key}",
            "fields": {"key": storage_key, "Content-Type": content_type},
        }

    async def delete(self, storage_key: str) -> None:
        self.delete_calls.append(storage_key)
        self.objects.pop(storage_key, None)
        self.content_types.pop(storage_key, None)

    async def head(self, storage_key: str) -> Any:
        from neura.storage.s3 import ObjectHead

        if storage_key not in self.objects:
            raise FileNotFoundError(storage_key)
        data = self.objects[storage_key]
        return ObjectHead(
            storage_key=storage_key,
            size_bytes=len(data),
            content_type=self.content_types.get(storage_key, "application/octet-stream"),
            etag=hashlib.md5(data, usedforsecurity=False).hexdigest(),
        )

    async def download(self, storage_key: str) -> bytes:
        if storage_key not in self.objects:
            raise FileNotFoundError(storage_key)
        return self.objects[storage_key]

    async def get_range(
        self,
        storage_key: str,
        start: int | None = None,
        end: int | None = None,
        *,
        suffix: int | None = None,
    ) -> Any:
        from neura.storage.s3 import RangedObject

        data = await self.download(storage_key)
        if suffix is not None:
            sliced = data[-suffix:] if suffix else b""
            start_i = len(data) - len(sliced)
            end_i = len(data) - 1 if data else 0
        else:
            start_i = start or 0
            end_i = end if end is not None else len(data) - 1
            sliced = data[start_i : end_i + 1]
        return RangedObject(
            data=sliced,
            content_type=self.content_types.get(storage_key, "application/octet-stream"),
            start=start_i,
            end=end_i,
            total_size=len(data),
        )


@pytest.fixture()
def patched_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> FakeS3Storage:
    from neura.agent_workbench.storage import AgentWorkbenchStorage
    from neura.workbench import workbench_mcp

    fake = FakeS3Storage()

    def _build_fake(_settings: object) -> Any:
        return AgentWorkbenchStorage(s3=fake, max_bytes=25 * 1024 * 1024)

    monkeypatch.setattr(workbench_mcp, "build_storage_from_settings", _build_fake)
    return fake


@pytest.fixture()
def shared_scope() -> Iterator[dict[str, Any]]:
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "shared",
            "client_id": "tok:abc123def456",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    yield scope
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest.fixture()
def user_scope() -> Iterator[dict[str, Any]]:
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": "user:11111111-1111-1111-1111-111111111111",
            "user_id": "11111111-1111-1111-1111-111111111111",
            "email": "tester@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    yield scope
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest.fixture()
def no_scope() -> Iterator[None]:
    token = mcp_auth.current_scope_var.set(None)
    yield None
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest.fixture()
def _no_fanout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the fan-out scheduler so unit tests don't spawn background tasks."""
    from neura.agent_orchestrator import fanout as legacy_orch

    def _noop(_coro: Any, *, log_key: str, **_kwargs: Any) -> None:
        # We still need to close the coroutine to avoid "coroutine never
        # awaited" warnings from pytest's warning filter.
        with contextlib.suppress(Exception):
            _coro.close()

    monkeypatch.setattr(legacy_orch, "_schedule_fanout", _noop)

    from neura.workbench import workbench_mcp

    async def _no_enqueue(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(workbench_mcp, "_enqueue_best_effort", _no_enqueue)

    async def _try_enqueue(job_name: str, **_kwargs: Any) -> tuple[str | None, str | None]:
        if job_name == "process_evidence_transcode":
            return "test-transcode-job", None
        return None, None

    monkeypatch.setattr(workbench_mcp, "_try_enqueue_job", _try_enqueue)


def get_tool_fn(mcp: Any, name: str) -> Any:
    """Return a registered FastMCP tool, or a module-level helper."""
    from neura.workbench import workbench_mcp

    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    helper = getattr(workbench_mcp, name, None)
    if callable(helper):
        return helper
    raise AssertionError(f"tool not registered: {name}")
