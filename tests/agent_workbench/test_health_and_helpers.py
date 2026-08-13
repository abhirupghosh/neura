"""Coverage padding: /ready route, degraded health, pool lifecycle, helpers.

These tests exercise the secondary paths (degraded states, public
setup-doc 503 branch, pool open/close, classify_bearer edge cases) so
each target module clears the 90% gate. They're cheap and orthogonal —
the happy-path coverage lives in the other files.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.agent_workbench import evidence_mcp, memory_mcp
from neura.agent_workbench import pool as pool_module
from neura.agent_workbench.config import AgentWorkbenchSettings

# ---------------------------------------------------------------------------
# AgentWorkbenchSettings — exercise all property paths
# ---------------------------------------------------------------------------


class TestAgentWorkbenchSettings:
    def test_database_url_prefers_agent_workbench(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_WORKBENCH_DATABASE_URL", "postgres://agent-workbench")
        monkeypatch.setenv("DATABASE_URL", "postgres://main-app")
        s = AgentWorkbenchSettings(_env_file=None)  # type: ignore[call-arg]
        assert s.database_url == "postgres://agent-workbench"

    def test_database_url_falls_back_to_main_app_db(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENT_WORKBENCH_DATABASE_URL", raising=False)
        monkeypatch.setenv("DATABASE_URL", "postgres://main-app")
        s = AgentWorkbenchSettings(_env_file=None)  # type: ignore[call-arg]
        assert s.database_url == "postgres://main-app"

    def test_database_url_coerces_sqlalchemy_scheme(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The SQLAlchemy-shaped DATABASE_URL is coerced for asyncpg."""
        monkeypatch.delenv("AGENT_WORKBENCH_DATABASE_URL", raising=False)
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@host:5432/neura")
        s = AgentWorkbenchSettings(_env_file=None)  # type: ignore[call-arg]
        assert s.database_url == "postgresql://u:p@host:5432/neura"

    def test_database_url_ignores_design_system_dsn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ADR-0027: the design-system DSN must never leak into this pool."""
        monkeypatch.delenv("AGENT_WORKBENCH_DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://design-system")
        s = AgentWorkbenchSettings(
            _env_file=None,  # type: ignore[call-arg]
            AGENT_WORKBENCH_DATABASE_URL="",
            DATABASE_URL="",
        )
        assert s.database_url is None

    def test_database_url_none_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENT_WORKBENCH_DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        s = AgentWorkbenchSettings(
            _env_file=None,  # type: ignore[call-arg]
            AGENT_WORKBENCH_DATABASE_URL="",
            DATABASE_URL="",
        )
        assert s.database_url is None

    def test_max_upload_bytes_property(self) -> None:
        s = AgentWorkbenchSettings(_env_file=None)  # type: ignore[call-arg]
        assert s.max_upload_bytes == 25 * 1024 * 1024

    def test_max_presign_bytes_property(self) -> None:
        s = AgentWorkbenchSettings(_env_file=None)  # type: ignore[call-arg]
        assert s.max_presign_bytes == 100 * 1024 * 1024

    def test_mcp_allowed_hosts_parsed(self) -> None:
        s = AgentWorkbenchSettings(
            _env_file=None,  # type: ignore[call-arg]
            AGENT_WORKBENCH_MCP_ALLOWED_HOSTS="a.com, b.com, ,  c.com",
        )
        assert s.mcp_allowed_hosts == ["a.com", "b.com", "c.com"]


# ---------------------------------------------------------------------------
# Pool module
# ---------------------------------------------------------------------------


class TestPoolModule:
    async def test_get_pool_raises_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``get_pool`` raises a clear error when no DSN is configured."""
        # Clear cache so monkeypatched env takes effect.
        from neura.agent_workbench.config import get_agent_workbench_settings

        get_agent_workbench_settings.cache_clear()
        monkeypatch.delenv("AGENT_WORKBENCH_DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setattr(pool_module, "_pool", None)
        # The settings model still reads `.env` — clear via env_file=None
        # by patching the singleton.
        monkeypatch.setattr(
            pool_module,
            "get_agent_workbench_settings",
            lambda: AgentWorkbenchSettings(
                _env_file=None,  # type: ignore[call-arg]
                AGENT_WORKBENCH_DATABASE_URL="",
                DATABASE_URL="",
            ),
        )
        with pytest.raises(pool_module.AgentWorkbenchNotConfiguredError):
            await pool_module.get_pool()

    async def test_pool_status_disconnected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(pool_module, "_pool", None)
        snap = await pool_module.pool_status()
        assert snap == {"state": "disconnected", "size": None, "free": None}

    async def test_pool_status_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = SimpleNamespace(_closed=True)
        monkeypatch.setattr(pool_module, "_pool", fake)
        snap = await pool_module.pool_status()
        assert snap == {"state": "closed", "size": None, "free": None}

    async def test_pool_status_connected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = SimpleNamespace(
            _closed=False,
            get_size=lambda: 5,
            get_idle_size=lambda: 2,
        )
        monkeypatch.setattr(pool_module, "_pool", fake)
        snap = await pool_module.pool_status()
        assert snap["state"] == "connected"
        assert snap["size"] == 5
        assert snap["free"] == 2

    async def test_close_pool_noop_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(pool_module, "_pool", None)
        # Should not raise.
        await pool_module.close_pool()
        assert pool_module._pool is None

    async def test_close_pool_closes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        closed = []
        fake = SimpleNamespace(close=AsyncMock(side_effect=lambda: closed.append(1)))
        monkeypatch.setattr(pool_module, "_pool", fake)
        await pool_module.close_pool()
        # After close_pool, the module-global must be None even on error path.
        assert pool_module._pool is None

    @pytest.mark.skipif(
        os.environ.get("AGENT_WORKBENCH_TEST_DATABASE_URL") is None,
        reason="requires Postgres DSN",
    )
    async def test_get_pool_opens_against_real_dsn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Exercise the actual ``asyncpg.create_pool`` open path."""
        from neura.agent_workbench.config import get_agent_workbench_settings

        # Reset the cached pool and settings.
        get_agent_workbench_settings.cache_clear()
        monkeypatch.setenv(
            "AGENT_WORKBENCH_DATABASE_URL",
            os.environ["AGENT_WORKBENCH_TEST_DATABASE_URL"],
        )
        monkeypatch.setattr(pool_module, "_pool", None)
        try:
            pool = await pool_module.get_pool()
            assert pool is not None
            # Second call returns the same cached pool (covers line 62).
            again = await pool_module.get_pool()
            assert again is pool
        finally:
            await pool_module.close_pool()
            get_agent_workbench_settings.cache_clear()


# ---------------------------------------------------------------------------
# /ready and /health degraded paths
# ---------------------------------------------------------------------------


@pytest.fixture()
def app_with_failing_pool(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Wire both MCP servers with a pool that times out on SELECT 1."""
    app = FastAPI()
    app.state.ctx = SimpleNamespace(db_pool=object())

    failing = SimpleNamespace(
        is_closing=lambda: False,
        # SELECT 1 raises — health snapshot reports degraded.
        fetchval=AsyncMock(side_effect=RuntimeError("simulated db crash")),
        _closed=False,
        get_size=lambda: 1,
        get_idle_size=lambda: 1,
    )

    async def _fake_get_pool() -> Any:
        return failing

    monkeypatch.setattr(evidence_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(memory_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(pool_module, "_pool", failing)

    evidence_mcp.register_pr_evidence_mcp(app)
    memory_mcp.register_agent_memory_mcp(app)
    return app


class TestDegradedHealth:
    def test_pr_evidence_health_reports_degraded(self, app_with_failing_pool: FastAPI) -> None:
        client = TestClient(app_with_failing_pool)
        resp = client.get(
            "/mcp/pr-evidence/health",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["checks"]["db_pool"]["status"] == "degraded"

    def test_pr_evidence_ready_returns_503(self, app_with_failing_pool: FastAPI) -> None:
        client = TestClient(app_with_failing_pool)
        resp = client.get(
            "/mcp/pr-evidence/ready",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        # Ready is strict — 503 when any check is degraded.
        assert resp.status_code == 503

    def test_agent_memory_ready_returns_503(self, app_with_failing_pool: FastAPI) -> None:
        client = TestClient(app_with_failing_pool)
        resp = client.get(
            "/mcp/agent-memory/ready",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        assert resp.status_code == 503

    def test_pr_evidence_ready_401_without_bearer(self, app_with_failing_pool: FastAPI) -> None:
        client = TestClient(app_with_failing_pool)
        resp = client.get("/mcp/pr-evidence/ready")
        assert resp.status_code == 401

    def test_agent_memory_ready_401_without_bearer(self, app_with_failing_pool: FastAPI) -> None:
        client = TestClient(app_with_failing_pool)
        resp = client.get("/mcp/agent-memory/ready")
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# health: db_pool not_configured + timeout branches
# ---------------------------------------------------------------------------


class TestCheckDbPoolEdges:
    async def test_evidence_db_pool_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _raises() -> Any:
            raise pool_module.AgentWorkbenchNotConfiguredError("nope")

        monkeypatch.setattr(evidence_mcp, "get_pool", _raises)
        monkeypatch.setattr(pool_module, "_pool", None)
        result = await evidence_mcp._check_db_pool()
        assert result["status"] == "degraded"
        assert "nope" in result["error"]

    async def test_evidence_db_pool_generic_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _raises() -> Any:
            raise RuntimeError("boom")

        monkeypatch.setattr(evidence_mcp, "get_pool", _raises)
        monkeypatch.setattr(pool_module, "_pool", None)
        result = await evidence_mcp._check_db_pool()
        assert result["status"] == "degraded"
        assert "RuntimeError" in result["error"]

    async def test_evidence_db_pool_is_closing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        closing = SimpleNamespace(is_closing=lambda: True)
        monkeypatch.setattr(pool_module, "_pool", None)

        async def _fake() -> Any:
            return closing

        monkeypatch.setattr(evidence_mcp, "get_pool", _fake)
        result = await evidence_mcp._check_db_pool()
        assert result["status"] == "degraded"
        assert result["error"] == "pool is closing"

    async def test_evidence_db_pool_select_1_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _slow(*_a: Any, **_kw: Any) -> Any:
            import asyncio

            await asyncio.sleep(10)

        fake = SimpleNamespace(
            is_closing=lambda: False,
            fetchval=_slow,
            _closed=False,
            get_size=lambda: 1,
            get_idle_size=lambda: 1,
        )
        monkeypatch.setattr(pool_module, "_pool", fake)

        async def _get() -> Any:
            return fake

        monkeypatch.setattr(evidence_mcp, "get_pool", _get)
        # Patch the timeout so the test doesn't actually wait 2 seconds.
        # asyncio.wait_for(... , timeout=2.0) — the body catches
        # TimeoutError. To force it we need fetchval to raise quickly.
        # Simpler: replace asyncio.wait_for with one that always raises.
        import asyncio

        async def _wait_for(_coro: Any, timeout: float) -> Any:
            raise TimeoutError

        monkeypatch.setattr(asyncio, "wait_for", _wait_for)
        result = await evidence_mcp._check_db_pool()
        assert result["status"] == "degraded"
        assert "exceeded 2.0s" in result["error"]

    async def test_memory_db_pool_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _raises() -> Any:
            raise pool_module.AgentWorkbenchNotConfiguredError("nope-memory")

        monkeypatch.setattr(memory_mcp, "get_pool", _raises)
        monkeypatch.setattr(pool_module, "_pool", None)
        result = await memory_mcp._check_db_pool()
        assert result["status"] == "degraded"

    async def test_memory_db_pool_select_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = SimpleNamespace(
            is_closing=lambda: False,
            fetchval=AsyncMock(side_effect=RuntimeError("hard fail")),
            _closed=False,
            get_size=lambda: 1,
            get_idle_size=lambda: 1,
        )
        monkeypatch.setattr(pool_module, "_pool", fake)

        async def _get() -> Any:
            return fake

        monkeypatch.setattr(memory_mcp, "get_pool", _get)
        result = await memory_mcp._check_db_pool()
        assert result["status"] == "degraded"
        assert "RuntimeError" in result["error"]


# ---------------------------------------------------------------------------
# mcp_auth helpers — bumps coverage
# ---------------------------------------------------------------------------


class TestMcpAuthHelpers:
    async def test_scope_key_auth_accessor(self) -> None:
        from neura.server.mcp_auth import SCOPE_KEY_AUTH, scope_key_auth

        assert scope_key_auth() == SCOPE_KEY_AUTH

    async def test_client_id_from_scope_anonymous(self) -> None:
        from neura.server.mcp_auth import client_id_from_scope

        assert client_id_from_scope(None) == "anonymous"

    async def test_client_id_from_scope_no_auth_header(self) -> None:
        from neura.server.mcp_auth import client_id_from_scope

        scope: dict[str, Any] = {"headers": []}
        assert client_id_from_scope(scope) == "anonymous"

    async def test_client_id_from_scope_rederive_from_header(self) -> None:
        from neura.server.mcp_auth import client_id_from_scope

        scope: dict[str, Any] = {"headers": [(b"authorization", b"Bearer abcdef")]}
        cid = client_id_from_scope(scope)
        assert cid.startswith("tok:")

    async def test_client_id_from_scope_empty_token(self) -> None:
        from neura.server.mcp_auth import client_id_from_scope

        scope: dict[str, Any] = {"headers": [(b"authorization", b"Bearer ")]}
        assert client_id_from_scope(scope) == "anonymous"

    async def test_client_id_from_scope_uses_auth_ctx(self) -> None:
        from neura.server.mcp_auth import SCOPE_KEY_AUTH, client_id_from_scope

        scope: dict[str, Any] = {
            "headers": [],
            SCOPE_KEY_AUTH: {"client_id": "user:abc"},
        }
        assert client_id_from_scope(scope) == "user:abc"

    async def test_client_ip_resolves(self) -> None:
        from neura.server.mcp_auth import client_ip

        assert client_ip({"client": ("1.2.3.4", 1234)}) == "1.2.3.4"
        assert client_ip({}) is None

    async def test_default_lookup_no_db_pool(self) -> None:
        from neura.server.mcp_auth import default_lookup_user_by_token

        # No app, no db_pool — must return None gracefully.
        result = await default_lookup_user_by_token({}, "any-token")
        assert result is None

    async def test_default_lookup_swallows_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.server import mcp_auth

        class _BrokenRepo:
            def __init__(self, *a: Any, **kw: Any) -> None:
                pass

            async def get_by_api_token(self, _token: str) -> Any:
                raise RuntimeError("db transient")

        import neura.db.repositories.user_repo as ur

        monkeypatch.setattr(ur, "UserRepository", _BrokenRepo)
        scope = {
            "app": SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(db_pool=object())))
        }
        result = await mcp_auth.default_lookup_user_by_token(scope, "tok")
        assert result is None

    async def test_check_bearer_token_true_false(self) -> None:
        """The ``check_bearer_token`` helper is a small adapter."""
        from neura.server.mcp_auth import check_bearer_token

        # No header → False
        checked = await check_bearer_token({"type": "http", "headers": []})
        assert checked is False

    async def test_unauthorized_response_logs_reason(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.server.mcp_auth import unauthorized_response

        events: list[tuple[str, dict[str, Any]]] = []

        class _Rec:
            def info(self, event: str, **fields: Any) -> None:
                events.append((event, fields))

            def warning(self, event: str, **fields: Any) -> None:
                events.append((event, fields))

            def exception(self, event: str, **fields: Any) -> None:
                events.append((event, fields))

        resp = await unauthorized_response(
            scope={"type": "http", "headers": [], "path": "/x", "client": None},
            log_event="test_evt",
            log=_Rec(),
        )
        assert resp.status_code == 401
        # The helper emits a denied log.
        assert any(e == "test_evt.auth" for e, _ in events)

    async def test_unauthorized_response_no_scope(self) -> None:
        from neura.server.mcp_auth import unauthorized_response

        resp = await unauthorized_response(scope=None)
        assert resp.status_code == 401

    async def test_middleware_passes_non_http_scope(self) -> None:
        """Non-http/non-websocket scopes pass through untouched."""
        from neura.server.mcp_auth import BearerAuthASGIMiddleware

        received: list[dict[str, Any]] = []

        async def _app(scope: Any, _r: Any, _s: Any) -> None:
            received.append(scope)

        mw = BearerAuthASGIMiddleware(_app)
        await mw({"type": "lifespan"}, lambda: None, lambda _x: None)  # type: ignore[arg-type]
        assert received == [{"type": "lifespan"}]

    async def test_instrumented_catches_unexpected_exception(self) -> None:
        """A raw exception inside a tool surfaces as ``server:internal_error``."""
        from neura.server.mcp_auth import instrumented

        @instrumented("buggy_tool", log_event="x.tool")
        async def buggy() -> Any:
            raise ValueError("oops")

        result = await buggy()
        assert result["error"]["category"] == "server"
        assert result["error"]["code"] == "internal_error"
        assert "correlation_id" in result["error"]

    async def test_instrumented_success_path_emits_log(self) -> None:
        from neura.server.mcp_auth import instrumented

        events: list[dict[str, Any]] = []

        class _Rec:
            def info(self, _e: str, **fields: Any) -> None:
                events.append(fields)

            def warning(self, _e: str, **fields: Any) -> None:
                events.append(fields)

            def exception(self, _e: str, **fields: Any) -> None:
                events.append(fields)

        @instrumented("good_tool", log_event="t", log=_Rec())
        async def good() -> dict[str, str]:
            return {"ok": "yes"}

        result = await good()
        assert result == {"ok": "yes"}
        assert events
        assert events[-1]["success"] is True


# ---------------------------------------------------------------------------
# StoredObject + S3Storage basic construction (no real boto calls)
# ---------------------------------------------------------------------------


class TestS3StorageConstruction:
    def test_construct_with_minimal_args(self) -> None:
        from neura.storage.s3 import S3Storage

        s = S3Storage(
            endpoint_url="https://r2.example.com",
            access_key="ak",
            secret_key="sk",
            bucket="b",
        )
        assert s.bucket == "b"

    def test_public_base_falls_back_to_endpoint(self) -> None:
        from neura.storage.s3 import S3Storage

        s = S3Storage(
            endpoint_url="https://r2.example.com/",
            access_key="ak",
            secret_key="sk",
            bucket="b",
        )
        # When public_base_url is empty, base is derived from endpoint.
        assert "r2.example.com" in s._public_base
        assert s._public_base.endswith("b")

    def test_explicit_empty_public_base_disables_public_urls(self) -> None:
        from neura.storage.s3 import S3Storage

        s = S3Storage(
            endpoint_url="https://r2.example.com/",
            access_key="ak",
            secret_key="sk",
            bucket="b",
            public_base_url="",
        )
        assert s._public_base == ""

    def test_no_endpoint_no_public_base(self) -> None:
        from neura.storage.s3 import S3Storage

        s = S3Storage(
            endpoint_url="",
            access_key="ak",
            secret_key="sk",
            bucket="b",
        )
        assert s._public_base == ""


# ---------------------------------------------------------------------------
# StoredObject dataclass smoke
# ---------------------------------------------------------------------------


class TestMigrationsRunner:
    """Drive the apply_pending loop end-to-end on a clean schema."""

    @pytest.mark.skipif(
        os.environ.get("AGENT_WORKBENCH_TEST_DATABASE_URL") is None,
        reason="requires Postgres DSN",
    )
    async def test_apply_pending_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A fresh apply records the migration; a second call records nothing.

        Uses a separate scratch database so dropping ``agent_workbench``
        in the test does NOT poison the integration suite running
        against the main test DB.
        """
        import asyncpg

        from neura.agent_workbench.migrations.runner import apply_pending

        # Build a scratch DB url alongside the main test DB.
        main_dsn = os.environ["AGENT_WORKBENCH_TEST_DATABASE_URL"]
        # Replace the database name with a scratch one.
        scratch_db = "neura_aw_migrations_scratch"
        # Connect to ``postgres`` to create / drop the scratch DB.
        admin_dsn = main_dsn.rsplit("/", 1)[0] + "/postgres"
        admin = await asyncpg.connect(dsn=admin_dsn)
        try:
            await admin.execute(f"DROP DATABASE IF EXISTS {scratch_db}")
            await admin.execute(f"CREATE DATABASE {scratch_db}")
        finally:
            await admin.close()

        scratch_dsn = main_dsn.rsplit("/", 1)[0] + f"/{scratch_db}"
        pool = await asyncpg.create_pool(dsn=scratch_dsn, min_size=1, max_size=2)
        try:
            first = await apply_pending(pool)
            assert "001_init" in first
            second = await apply_pending(pool)
            assert second == []
        finally:
            await pool.close()
            # Drop the scratch DB so re-runs are clean.
            admin = await asyncpg.connect(dsn=admin_dsn)
            try:
                await admin.execute(f"DROP DATABASE IF EXISTS {scratch_db}")
            finally:
                await admin.close()

    def test_version_from_path(self) -> None:
        from pathlib import Path

        from neura.agent_workbench.migrations.runner import _version_from

        assert _version_from(Path("/x/001_init.sql")) == "001_init"

    def test_discover_files_includes_init(self) -> None:
        from neura.agent_workbench.migrations.runner import _discover_files

        files = _discover_files()
        names = [f.name for f in files]
        assert "001_init.sql" in names

    async def test_cli_main_raises_without_dsn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``_cli_main`` raises SystemExit with a helpful message when env unset."""
        from neura.agent_workbench.migrations.runner import _cli_main

        monkeypatch.delenv("AGENT_WORKBENCH_DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with pytest.raises(SystemExit):
            await _cli_main()


class TestStoredObject:
    def test_fields(self) -> None:
        from neura.storage.s3 import StoredObject

        obj = StoredObject(
            storage_key="k",
            size_bytes=10,
            checksum_sha256="x" * 64,
            content_type="text/plain",
            public_url=None,
        )
        assert obj.storage_key == "k"
        assert obj.public_url is None


# ---------------------------------------------------------------------------
# S3Storage methods — mock the aioboto3 client
# ---------------------------------------------------------------------------


class _AsyncCtx:
    """Async context manager that yields a single sentinel."""

    def __init__(self, value: Any) -> None:
        self._value = value

    async def __aenter__(self) -> Any:
        return self._value

    async def __aexit__(self, *_a: Any) -> None:
        return None


class TestS3StorageMethods:
    """Drive the four S3Storage methods with a stubbed aioboto3 client."""

    def _build(self, monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> Any:
        """Construct an S3Storage with the session's client replaced.

        Returns ``(storage, fake_client)`` so tests can inspect calls.
        """
        from neura.storage.s3 import S3Storage

        fake_client = AsyncMock()
        # All four operations resolve to no-op awaits in tests.
        fake_client.head_bucket = AsyncMock()
        fake_client.create_bucket = AsyncMock()
        fake_client.put_object = AsyncMock()
        fake_client.delete_object = AsyncMock()
        fake_client.generate_presigned_url = AsyncMock(
            return_value="https://signed.example.com/foo?sig=abc"
        )

        s = S3Storage(
            endpoint_url=kwargs.get("endpoint_url", "https://r2.example.com"),
            access_key=kwargs.get("access_key", "ak"),
            secret_key=kwargs.get("secret_key", "sk"),
            bucket=kwargs.get("bucket", "b"),
            public_base_url=kwargs.get("public_base_url", "https://public.example.com"),
            supports_object_acl=kwargs.get("supports_object_acl", False),
        )
        monkeypatch.setattr(
            s,
            "_client",
            lambda: _AsyncCtx(fake_client),
        )
        return s, fake_client

    async def test_upload_writes_bytes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch)
        out = await s.upload(
            storage_key="some/key",
            data=b"hello",
            content_type="text/plain",
            public=False,
        )
        assert out.size_bytes == 5
        assert out.content_type == "text/plain"
        assert out.public_url is None
        client.put_object.assert_awaited_once()
        kwargs = client.put_object.call_args.kwargs
        assert kwargs["Key"] == "some/key"
        assert kwargs["Body"] == b"hello"
        assert kwargs["ContentType"] == "text/plain"
        # ACL only set when supports_object_acl=True.
        assert "ACL" not in kwargs

    async def test_upload_acl_when_supported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch, supports_object_acl=True)
        await s.upload(
            storage_key="k",
            data=b"hi",
            content_type="text/plain",
            public=True,
        )
        assert client.put_object.call_args.kwargs["ACL"] == "public-read"

    async def test_upload_public_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, _ = self._build(monkeypatch)
        out = await s.upload(
            storage_key="some/key",
            data=b"hi",
            content_type="image/png",
            public=True,
        )
        assert out.public_url == "https://public.example.com/some/key"

    async def test_delete_calls_s3(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch)
        await s.delete("k")
        client.delete_object.assert_awaited_once()
        assert client.delete_object.call_args.kwargs["Key"] == "k"

    async def test_presign_get(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch)
        url = await s.presign_get("k", expires_in=600)
        assert url == "https://signed.example.com/foo?sig=abc"
        client.generate_presigned_url.assert_awaited_once()
        kwargs = client.generate_presigned_url.call_args.kwargs
        assert kwargs["ExpiresIn"] == 600

    async def test_presign_put(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch)
        url = await s.presign_put("k", expires_in=600, content_type="video/webm")
        assert url == "https://signed.example.com/foo?sig=abc"
        client.generate_presigned_url.assert_awaited_once()
        args, kwargs = client.generate_presigned_url.call_args
        assert args[0] == "put_object"
        assert kwargs["ExpiresIn"] == 600
        assert kwargs["HttpMethod"] == "PUT"
        assert kwargs["Params"]["Key"] == "k"
        assert kwargs["Params"]["ContentType"] == "video/webm"

    async def test_head(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.storage.s3 import ObjectHead

        s, client = self._build(monkeypatch)
        client.head_object = AsyncMock(
            return_value={
                "ContentLength": 42,
                "ContentType": "video/webm",
                "ETag": '"abc123"',
            }
        )
        out = await s.head("k")
        assert isinstance(out, ObjectHead)
        assert out.storage_key == "k"
        assert out.size_bytes == 42
        assert out.content_type == "video/webm"
        assert out.etag == "abc123"
        client.head_object.assert_awaited_once()
        assert client.head_object.call_args.kwargs["Key"] == "k"
        assert client.head_object.call_args.kwargs["Bucket"] == "b"

    async def test_get_range(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch)

        class _Body:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, *_a: Any) -> None:
                return None

            async def read(self) -> bytes:
                return b"ello"

        client.get_object = AsyncMock(
            return_value={
                "Body": _Body(),
                "ContentType": "video/webm",
                "ContentRange": "bytes 1-4/5",
                "ContentLength": 4,
            }
        )
        out = await s.get_range("k", 1, 4)
        assert out.data == b"ello"
        assert out.start == 1
        assert out.end == 4
        assert out.total_size == 5
        assert out.content_type == "video/webm"
        assert client.get_object.call_args.kwargs["Range"] == "bytes=1-4"

    async def test_ensure_bucket_head_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        s, client = self._build(monkeypatch)
        await s.ensure_bucket()
        client.head_bucket.assert_awaited_once()
        client.create_bucket.assert_not_awaited()

    async def test_ensure_bucket_creates_on_head_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        s, client = self._build(monkeypatch)
        client.head_bucket = AsyncMock(side_effect=RuntimeError("404"))
        await s.ensure_bucket()
        client.create_bucket.assert_awaited_once()

    async def test_client_factory_returns_context_manager(self) -> None:
        """``_client`` returns an aioboto3 session.client(...) — duck-type check."""
        from neura.storage.s3 import S3Storage

        s = S3Storage(
            endpoint_url="https://r2.example.com",
            access_key="ak",
            secret_key="sk",
            bucket="b",
        )
        # The aioboto3 session returns a ClientCreatorContext. We assert
        # the call is producing a recognisable object — not entering it
        # (that would actually open a connection).
        import contextlib

        ctx = s._client()
        try:
            assert hasattr(ctx, "__aenter__")
        finally:
            # Close the coroutine to clean up the unawaited warning.
            close = getattr(ctx, "close", None)
            if callable(close):
                with contextlib.suppress(Exception):
                    await close()
