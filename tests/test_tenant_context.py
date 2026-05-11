"""Tests for the Phase 0a tenant scope helpers."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.db.tenant_context import (
    DEFAULT_TENANT_ID,
    OWNER_USER_GUC,
    TENANT_GUC,
    owner_user_scope,
    set_owner_user_context,
    set_tenant_context,
    tenant_scope,
    with_tenant,
)
from neura.server.middleware import TenantContextMiddleware


@pytest.mark.asyncio
async def test_tenant_scope_sets_guc_via_set_config():
    conn = MagicMock()
    conn.fetchval = AsyncMock(return_value="acme")
    conn.is_in_transaction = MagicMock(return_value=True)

    async with tenant_scope(conn, "acme"):
        pass

    conn.fetchval.assert_awaited_once_with(f"SELECT set_config('{TENANT_GUC}', $1, true)", "acme")


@pytest.mark.asyncio
async def test_set_tenant_context_sets_named_guc():
    conn = MagicMock()
    conn.fetchval = AsyncMock(return_value="acme")

    await set_tenant_context(conn, "acme")

    conn.fetchval.assert_awaited_once_with(f"SELECT set_config('{TENANT_GUC}', $1, true)", "acme")


@pytest.mark.asyncio
async def test_set_owner_user_context_sets_named_guc():
    conn = MagicMock()
    conn.fetchval = AsyncMock(return_value="user-1")

    await set_owner_user_context(conn, "user-1")

    conn.fetchval.assert_awaited_once_with(
        f"SELECT set_config('{OWNER_USER_GUC}', $1, true)", "user-1"
    )


@pytest.mark.asyncio
async def test_tenant_scope_yields_under_normal_conditions():
    conn = MagicMock()
    conn.fetchval = AsyncMock(return_value="acme")
    conn.is_in_transaction = MagicMock(return_value=True)

    yielded = False
    async with tenant_scope(conn, "acme"):
        yielded = True
    assert yielded is True


@pytest.mark.asyncio
async def test_tenant_scope_rejects_empty_tenant():
    conn = MagicMock()
    conn.fetchval = AsyncMock()
    conn.is_in_transaction = MagicMock(return_value=True)
    with pytest.raises(ValueError, match="non-empty"):
        async with tenant_scope(conn, ""):
            pass
    conn.fetchval.assert_not_awaited()


@pytest.mark.asyncio
async def test_tenant_scope_rejects_no_active_transaction():
    conn = MagicMock()
    conn.fetchval = AsyncMock()
    conn.is_in_transaction = MagicMock(return_value=False)
    with pytest.raises(RuntimeError, match="active transaction"):
        async with tenant_scope(conn, "acme"):
            pass
    conn.fetchval.assert_not_awaited()


@pytest.mark.asyncio
async def test_tenant_scope_sets_optional_owner_context():
    conn = MagicMock()
    conn.fetchval = AsyncMock(side_effect=["acme", "user-1"])
    conn.is_in_transaction = MagicMock(return_value=True)

    async with tenant_scope(conn, "acme", owner_user_id="user-1"):
        pass

    conn.fetchval.assert_any_await(f"SELECT set_config('{TENANT_GUC}', $1, true)", "acme")
    conn.fetchval.assert_any_await(f"SELECT set_config('{OWNER_USER_GUC}', $1, true)", "user-1")
    assert conn.fetchval.await_count == 2


@pytest.mark.asyncio
async def test_owner_user_scope_sets_owner_guc():
    conn = MagicMock()
    conn.fetchval = AsyncMock(return_value="user-1")
    conn.is_in_transaction = MagicMock(return_value=True)

    async with owner_user_scope(conn, "user-1"):
        pass

    conn.fetchval.assert_awaited_once_with(
        f"SELECT set_config('{OWNER_USER_GUC}', $1, true)", "user-1"
    )


@pytest.mark.asyncio
async def test_owner_user_scope_rejects_empty_owner():
    conn = MagicMock()
    conn.fetchval = AsyncMock()
    conn.is_in_transaction = MagicMock(return_value=True)

    with pytest.raises(ValueError, match="owner_user_id"):
        async with owner_user_scope(conn, ""):
            pass

    conn.fetchval.assert_not_awaited()


@pytest.mark.asyncio
async def test_with_tenant_noop_on_mysql():
    pool = MagicMock()
    pool.dialect = "mysql"
    pool.pool = MagicMock()  # would error if accessed

    async with with_tenant(pool, "acme") as conn:
        assert conn is None


@pytest.mark.asyncio
async def test_with_tenant_raises_when_pool_not_connected():
    pool = MagicMock()
    pool.dialect = "postgres"
    pool.pool = None

    with pytest.raises(RuntimeError, match="not connected"):
        async with with_tenant(pool, "acme"):
            pass


@pytest.mark.asyncio
async def test_with_tenant_acquires_connection_and_sets_guc():
    pg_conn = MagicMock()
    pg_conn.fetchval = AsyncMock(return_value="acme")

    txn_cm = MagicMock()
    txn_cm.__aenter__ = AsyncMock(return_value=None)
    txn_cm.__aexit__ = AsyncMock(return_value=None)
    pg_conn.transaction = MagicMock(return_value=txn_cm)

    acquire_cm = MagicMock()
    acquire_cm.__aenter__ = AsyncMock(return_value=pg_conn)
    acquire_cm.__aexit__ = AsyncMock(return_value=None)

    pool = MagicMock()
    pool.dialect = "postgres"
    pool.pool = MagicMock()
    pool.pool.acquire = MagicMock(return_value=acquire_cm)

    async with with_tenant(pool, "acme") as conn:
        assert conn is pg_conn

    pg_conn.fetchval.assert_awaited_once_with(
        f"SELECT set_config('{TENANT_GUC}', $1, true)", "acme"
    )
    pg_conn.transaction.assert_called_once()


@pytest.mark.asyncio
async def test_with_tenant_uses_default_tenant_when_omitted():
    pg_conn = MagicMock()
    pg_conn.fetchval = AsyncMock(return_value=DEFAULT_TENANT_ID)

    txn_cm = MagicMock()
    txn_cm.__aenter__ = AsyncMock(return_value=None)
    txn_cm.__aexit__ = AsyncMock(return_value=None)
    pg_conn.transaction = MagicMock(return_value=txn_cm)

    acquire_cm = MagicMock()
    acquire_cm.__aenter__ = AsyncMock(return_value=pg_conn)
    acquire_cm.__aexit__ = AsyncMock(return_value=None)

    pool = MagicMock()
    pool.dialect = "postgres"
    pool.pool = MagicMock()
    pool.pool.acquire = MagicMock(return_value=acquire_cm)

    async with with_tenant(pool):
        pass

    pg_conn.fetchval.assert_awaited_once_with(
        f"SELECT set_config('{TENANT_GUC}', $1, true)", DEFAULT_TENANT_ID
    )


@pytest.mark.asyncio
async def test_with_tenant_applies_optional_owner_context():
    pg_conn = MagicMock()
    pg_conn.fetchval = AsyncMock(side_effect=["acme", "user-1"])

    txn_cm = MagicMock()
    txn_cm.__aenter__ = AsyncMock(return_value=None)
    txn_cm.__aexit__ = AsyncMock(return_value=None)
    pg_conn.transaction = MagicMock(return_value=txn_cm)

    acquire_cm = MagicMock()
    acquire_cm.__aenter__ = AsyncMock(return_value=pg_conn)
    acquire_cm.__aexit__ = AsyncMock(return_value=None)

    pool = MagicMock()
    pool.dialect = "postgres"
    pool.pool = MagicMock()
    pool.pool.acquire = MagicMock(return_value=acquire_cm)

    async with with_tenant(pool, "acme", owner_user_id="user-1"):
        pass

    pg_conn.fetchval.assert_any_await(f"SELECT set_config('{TENANT_GUC}', $1, true)", "acme")
    pg_conn.fetchval.assert_any_await(f"SELECT set_config('{OWNER_USER_GUC}', $1, true)", "user-1")
    assert pg_conn.fetchval.await_count == 2


def test_tenant_middleware_sets_default_tenant_on_request_state():
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)

    @app.get("/_t")
    def _t(request: Request):
        return {"tenant_id": request.state.tenant_id}

    with TestClient(app) as client:
        resp = client.get("/_t")
    assert resp.status_code == 200
    assert resp.json() == {"tenant_id": DEFAULT_TENANT_ID}


def test_tenant_middleware_honors_explicit_default():
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware, default_tenant_id="acme")

    @app.get("/_t")
    def _t(request: Request):
        return {"tenant_id": request.state.tenant_id}

    with TestClient(app) as client:
        resp = client.get("/_t")
    assert resp.status_code == 200
    assert resp.json() == {"tenant_id": "acme"}
