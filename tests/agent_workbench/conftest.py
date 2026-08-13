"""Shared fixtures for the agent-workbench test suite (NEURA-535).

Three layers of fixtures live here:

1. **Live Postgres pool** (``pg_pool``) for repository integration tests.
   Connects to whatever ``AGENT_WORKBENCH_TEST_DATABASE_URL`` /
   ``AGENT_WORKBENCH_DATABASE_URL`` / ``DESIGN_SYSTEM_DATABASE_URL``
   resolves to (or skips the integration tests entirely with a clear
   message when nothing is configured). Migrations are applied once per
   session via a module-level flag; tables are truncated between tests.
2. **Mocked R2 storage** (``r2_storage_mock``) — a drop-in fake for
   :class:`neura.storage.s3.S3Storage` that records every PUT/DELETE/
   presign call so tests can assert against them.
3. **Auth context shims** — ``shared_scope`` / ``user_scope`` /
   ``no_scope`` set the in-flight :data:`current_scope_var` so unit
   tests of MCP tool bodies can exercise the auth gate without spinning
   up an HTTP server.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest
import pytest_asyncio

from neura.agent_workbench import pool as pool_module
from neura.agent_workbench.config import get_agent_workbench_settings
from neura.agent_workbench.migrations.runner import apply_pending
from neura.agent_workbench.pool import _register_codecs
from neura.config import get_settings
from neura.server import mcp_auth
from neura.storage.s3 import StoredObject

# ---------------------------------------------------------------------------
# DSN resolution + skip-marker for the live-Postgres integration tests
# ---------------------------------------------------------------------------


def _resolve_test_dsn() -> str | None:
    """Return the DSN to use for the integration suite, or ``None`` to skip.

    Resolution order:
    1. ``AGENT_WORKBENCH_TEST_DATABASE_URL`` — explicit override for CI.
    2. ``AGENT_WORKBENCH_DATABASE_URL``.

    Deliberately does NOT fall back to ``DATABASE_URL`` even though the
    production pool does (ADR-0027): CI's test job exports DATABASE_URL
    for the app-level suites, and activating these integration fixtures
    there pollutes the database that the "Verify Alembic migrations"
    step expects to be pristine (037 dies on the pre-created
    ``ticket_claim``). Tests opt in explicitly.
    """
    from neura.agent_workbench.config import _coerce_to_asyncpg

    for key in (
        "AGENT_WORKBENCH_TEST_DATABASE_URL",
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
        "Agent-workbench integration tests require a Postgres DSN. "
        "Set AGENT_WORKBENCH_TEST_DATABASE_URL or "
        "AGENT_WORKBENCH_DATABASE_URL to opt in."
    ),
)


_TABLES = (
    "agent_workbench.pr_link",
    "agent_workbench.pr_evidence",
    "agent_workbench.agent_learning",
)


# ---------------------------------------------------------------------------
# Settings isolation — keep every test deterministic
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Clear cached settings + set the bare-minimum env between tests."""
    get_settings.cache_clear()
    get_agent_workbench_settings.cache_clear()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("API_AUTH_TOKEN", "test-shared-token")
    # Force the storage / size-cap defaults so any test can rely on them.
    monkeypatch.setenv("AGENT_WORKBENCH_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024))
    yield
    get_settings.cache_clear()
    get_agent_workbench_settings.cache_clear()


# ---------------------------------------------------------------------------
# Live-Postgres pool: created fresh per test (pytest-asyncio function-loop)
# ---------------------------------------------------------------------------


_MIGRATIONS_APPLIED = False


@pytest_asyncio.fixture()
async def pg_pool() -> asyncpg.Pool:
    """A per-test asyncpg pool against the configured test Postgres.

    pytest-asyncio runs every async test on its own event loop in auto
    mode, so we open a fresh pool per test. Migrations are applied once
    per process via a module-level flag — they're idempotent regardless,
    but skipping the work after the first call keeps the suite snappy.

    The pool is closed in the teardown. Tables are truncated before
    AND after so a crashed test can't leave state behind.
    """
    global _MIGRATIONS_APPLIED
    if _DSN is None:
        pytest.skip("no Postgres DSN configured for agent-workbench integration tests")

    pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=4, init=_register_codecs)
    try:
        if not _MIGRATIONS_APPLIED:
            await apply_pending(pool)
            _MIGRATIONS_APPLIED = True
        async with pool.acquire() as conn:
            await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        yield pool
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()


# ---------------------------------------------------------------------------
# Fake R2 storage
# ---------------------------------------------------------------------------


class FakeS3Storage:
    """Drop-in replacement for :class:`neura.storage.s3.S3Storage`.

    Records every method call on ``upload_calls`` / ``delete_calls`` /
    ``presign_calls`` so tests can assert against them. ``upload``
    returns a :class:`StoredObject` with a deterministic sha256, and
    ``presign_get`` returns ``"https://r2.test/presigned/<key>?ttl=<ttl>"``.
    """

    def __init__(
        self,
        *,
        bucket: str = "neura-agent-workbench-test",
        public_base_url: str = "https://r2-public.test",
        supports_public: bool = True,
        upload_should_raise: bool = False,
        delete_should_raise: bool = False,
        presign_should_raise: bool = False,
    ) -> None:
        self._bucket = bucket
        self._public_base = public_base_url
        self._supports_public = supports_public
        self.upload_should_raise = upload_should_raise
        self.delete_should_raise = delete_should_raise
        self.presign_should_raise = presign_should_raise
        self.upload_calls: list[dict[str, Any]] = []
        self.delete_calls: list[str] = []
        self.presign_calls: list[tuple[str, int]] = []
        self.presign_put_calls: list[tuple[str, int, str]] = []
        self.head_calls: list[str] = []
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}

    @property
    def bucket(self) -> str:
        return self._bucket

    async def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
        public: bool,
    ) -> StoredObject:
        self.upload_calls.append(
            {
                "storage_key": storage_key,
                "size": len(data),
                "content_type": content_type,
                "public": public,
            }
        )
        if self.upload_should_raise:
            raise RuntimeError("simulated R2 outage")
        self.objects[storage_key] = data
        self.content_types[storage_key] = content_type
        return StoredObject(
            storage_key=storage_key,
            size_bytes=len(data),
            checksum_sha256=hashlib.sha256(data).hexdigest(),
            content_type=content_type,
            public_url=(
                f"{self._public_base}/{storage_key}"
                if (public and self._supports_public and self._public_base)
                else None
            ),
        )

    async def delete(self, storage_key: str) -> None:
        self.delete_calls.append(storage_key)
        if self.delete_should_raise:
            raise RuntimeError("simulated R2 delete failure")
        self.objects.pop(storage_key, None)
        self.content_types.pop(storage_key, None)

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

    async def presign_post(
        self,
        storage_key: str,
        expires_in: int = 600,
        *,
        content_type: str = "application/octet-stream",
        max_bytes: int,
    ) -> dict[str, Any]:
        return {
            "url": f"https://r2.test/post/{storage_key}?ttl={expires_in}&max={max_bytes}",
            "fields": {"key": storage_key, "Content-Type": content_type},
        }

    async def presign_get(self, storage_key: str, expires_in: int = 3600) -> str:
        self.presign_calls.append((storage_key, expires_in))
        if self.presign_should_raise:
            raise RuntimeError("simulated presign failure")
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
        if self.presign_should_raise:
            raise RuntimeError("simulated presign failure")
        return f"https://r2.test/put/{storage_key}?ttl={expires_in}"

    async def head(self, storage_key: str) -> Any:
        from neura.storage.s3 import ObjectHead

        self.head_calls.append(storage_key)
        if storage_key not in self.objects:
            raise FileNotFoundError(storage_key)
        data = self.objects[storage_key]
        return ObjectHead(
            storage_key=storage_key,
            size_bytes=len(data),
            content_type=self.content_types.get(storage_key, "application/octet-stream"),
            etag=hashlib.md5(data, usedforsecurity=False).hexdigest(),
        )


@pytest.fixture()
def r2_storage_mock() -> FakeS3Storage:
    """A fresh fake S3 client per test."""
    return FakeS3Storage()


@pytest.fixture()
def patched_storage(
    monkeypatch: pytest.MonkeyPatch, r2_storage_mock: FakeS3Storage
) -> FakeS3Storage:
    """Patch the storage facade so MCP tools use the fake R2 client.

    Patches :func:`build_storage_from_settings` (used by the evidence
    server via ``_storage()``) to return an
    :class:`AgentWorkbenchStorage` wrapping ``r2_storage_mock`` with the
    same 25-MB cap the tests assume.
    """
    from neura.agent_workbench import evidence_mcp, storage

    def _build_fake(_settings: object) -> Any:
        return storage.AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=25 * 1024 * 1024)

    monkeypatch.setattr(evidence_mcp, "build_storage_from_settings", _build_fake)
    return r2_storage_mock


# ---------------------------------------------------------------------------
# Auth-scope shims for in-process MCP tool tests
# ---------------------------------------------------------------------------


@pytest.fixture()
def shared_scope() -> Iterator[dict[str, Any]]:
    """Install a shared-token auth context into the contextvar.

    Returns the context dict so individual tests can inspect it. The
    fixture resets the contextvar back to its previous value on teardown.
    """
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
    """Install a per-user auth context into the contextvar."""
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": "user:test-user-id",
            "user_id": "test-user-id",
            "email": "tester@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    yield scope
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest.fixture()
def no_scope() -> Iterator[None]:
    """Ensure the contextvar is empty for the test body."""
    token = mcp_auth.current_scope_var.set(None)
    yield None
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


# ---------------------------------------------------------------------------
# Tool-fetching helper (used across both evidence + memory tests)
# ---------------------------------------------------------------------------


def get_tool_fn(mcp: Any, name: str) -> Any:
    """Return the raw async callable behind a registered FastMCP tool."""
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


# ---------------------------------------------------------------------------
# Pool patching for MCP tool tests (point at the live pool)
# ---------------------------------------------------------------------------


@pytest.fixture()
def patched_pool(monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool) -> asyncpg.Pool:
    """Wire ``get_pool`` in both MCP modules to the live test pool.

    Lets the MCP tool tests run actual SQL while keeping the pool
    lifecycle owned by the per-test fixture above.
    """
    from neura.agent_workbench import evidence_mcp, memory_mcp

    async def _fake_get_pool() -> asyncpg.Pool:
        return pg_pool

    monkeypatch.setattr(evidence_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(memory_mcp, "get_pool", _fake_get_pool)
    # The shared module pool slot must also yield the same pool so
    # ``pool_status`` reflects reality.
    monkeypatch.setattr(pool_module, "_pool", pg_pool)
    return pg_pool


@pytest.fixture()
def mock_pool(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """A fully-mocked pool for tests that don't need real SQL.

    ``is_closing()`` returns False; ``fetchval`` defaults to 1;
    ``fetchrow``/``fetch``/``execute`` default to None/[]/"DELETE 0".
    """
    pool = AsyncMock()
    pool.is_closing = lambda: False
    pool.fetchval = AsyncMock(return_value=1)
    pool.fetchrow = AsyncMock(return_value=None)
    pool.fetch = AsyncMock(return_value=[])
    pool.execute = AsyncMock(return_value="DELETE 0")

    from neura.agent_workbench import evidence_mcp, memory_mcp

    async def _fake_get_pool() -> Any:
        return pool

    monkeypatch.setattr(evidence_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(memory_mcp, "get_pool", _fake_get_pool)
    return pool
