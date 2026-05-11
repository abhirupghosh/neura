"""Per-connection tenant scope for Postgres Row-Level Security.

Sets the ``app.current_tenant_id`` GUC for the duration of a transaction so
RLS policies of the form ``USING (tenant_id = current_setting('app.current_tenant_id'))``
can isolate rows by tenant. Personal-tier policies also use
``app.current_owner_user_id`` for encrypted per-owner tables.

v1 is single-tenant: every request, cron, and worker uses
:data:`DEFAULT_TENANT_ID`. The signature is multi-tenant ready so Phase 0b+
can swap the source without touching call sites.

The helpers no-op on MySQL — RLS is Postgres-only and MySQL deploys keep their
existing access patterns during the cutover window.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import asyncpg

    from neura.db.connection import DatabasePool

DEFAULT_TENANT_ID = "platform"
TENANT_GUC = "app.current_tenant_id"
OWNER_USER_GUC = "app.current_owner_user_id"


def _require_context_value(name: str, value: str) -> None:
    if not value:
        raise ValueError(f"{name} must be a non-empty string")


async def set_tenant_context(conn: asyncpg.Connection, tenant_id: str) -> None:
    """Bind the tenant GUC for the active transaction."""
    _require_context_value("tenant_id", tenant_id)
    await conn.fetchval(f"SELECT set_config('{TENANT_GUC}', $1, true)", tenant_id)


async def set_owner_user_context(conn: asyncpg.Connection, owner_user_id: str) -> None:
    """Bind the personal-tier owner GUC for the active transaction."""
    _require_context_value("owner_user_id", owner_user_id)
    await conn.fetchval(f"SELECT set_config('{OWNER_USER_GUC}', $1, true)", owner_user_id)


@asynccontextmanager
async def tenant_scope(
    conn: asyncpg.Connection,
    tenant_id: str,
    owner_user_id: str | None = None,
) -> AsyncIterator[None]:
    """Bind tenant and optional owner context for the active transaction.

    Postgres ``SET LOCAL`` doesn't accept bound parameters, so we use
    ``set_config(name, value, is_local=true)`` which does. The setting is
    cleared automatically when the transaction commits or rolls back, so the
    connection is safe to return to the pool.

    Must be called inside an active transaction; otherwise Postgres treats
    ``is_local=true`` as a no-op and the GUC leaks to the next caller of the
    connection.
    """
    if not conn.is_in_transaction():
        raise RuntimeError(
            "tenant_scope must be called within an active transaction; "
            "otherwise SET LOCAL persists across connection reuse"
        )
    await set_tenant_context(conn, tenant_id)
    if owner_user_id is not None:
        await set_owner_user_context(conn, owner_user_id)
    yield


@asynccontextmanager
async def owner_user_scope(
    conn: asyncpg.Connection,
    owner_user_id: str,
) -> AsyncIterator[None]:
    """Bind ``app.current_owner_user_id`` for personal-tier reads and writes."""
    if not conn.is_in_transaction():
        raise RuntimeError(
            "owner_user_scope must be called within an active transaction; "
            "otherwise SET LOCAL persists across connection reuse"
        )
    await set_owner_user_context(conn, owner_user_id)
    yield


@asynccontextmanager
async def with_tenant(
    pool: DatabasePool,
    tenant_id: str = DEFAULT_TENANT_ID,
    owner_user_id: str | None = None,
) -> AsyncIterator[asyncpg.Connection | None]:
    """Acquire a Postgres connection, open a transaction, and apply the tenant scope.

    Yields the asyncpg connection so callers can run their queries inside the
    same transaction as the GUC bind. On MySQL the helper yields ``None`` and
    does nothing — call sites should branch on ``pool.dialect`` if they need
    a connection on both dialects.
    """
    if pool.dialect != "postgres":
        yield None
        return
    if pool.pool is None:
        raise RuntimeError("Database pool not connected")
    async with (
        pool.pool.acquire() as conn,
        conn.transaction(),
        tenant_scope(conn, tenant_id, owner_user_id=owner_user_id),
    ):
        yield conn
