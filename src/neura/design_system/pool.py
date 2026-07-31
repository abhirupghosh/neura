"""asyncpg pool lifecycle for the design-system Postgres.

The pool is intentionally module-scoped (not stuffed into Neura's
``AppContext``) so the design-system module remains self-contained and
testable in isolation. ``get_pool`` is async and idempotent; ``close_pool``
is awaitable and safe to call when no pool exists.
"""

from __future__ import annotations

import asyncio
import json

import asyncpg
import structlog

from neura.design_system.config import get_design_system_settings

logger = structlog.get_logger(__name__)

_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()


class DesignSystemNotConfiguredError(RuntimeError):
    """Raised when callers ask for the pool but no DSN is configured."""


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Install JSON codecs on every pool connection.

    asyncpg returns ``jsonb`` and ``json`` columns as raw text by default.
    Registering codecs at pool-init time guarantees every consumer
    (readers via repositories, writers via routers) sees the same
    Python-typed values — preventing the silent double-encode that
    happens when only some connections have the codec installed and
    a writer's ``$N::jsonb`` binding gets ``json.dumps``-wrapped twice.
    """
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


async def get_pool() -> asyncpg.Pool:
    """Return (and lazily create) the module-scoped asyncpg pool.

    Raises :class:`DesignSystemNotConfiguredError` when
    ``DESIGN_SYSTEM_DATABASE_URL`` is unset.
    """
    global _pool
    if _pool is not None:
        return _pool

    settings = get_design_system_settings()
    dsn = settings.database_url
    if not dsn:
        raise DesignSystemNotConfiguredError(
            "DESIGN_SYSTEM_DATABASE_URL is not configured. "
            "Set it to the asyncpg DSN of the design-system Postgres "
            "(role: design_system_reader)."
        )

    async with _pool_lock:
        # Re-check under the lock to avoid a race between concurrent callers.
        if _pool is not None:
            return _pool
        logger.info("design_system.pool.connecting")
        # ``command_timeout=30`` is intentional: no single read query in
        # this module should ever exceed 30s. The MCP server (which
        # consumes this pool) caps user input to bounded ``LIMIT`` values
        # so timeouts here mean the DB is misbehaving, not that the
        # caller asked for too much. The MCP ``/health`` endpoint uses a
        # tighter 2s timeout on its ``SELECT 1`` ping so that probe never
        # blocks behind a slow query.
        # ``search_path=design_system,public`` — post ADR-0027 the
        # design-system tables live in the ``design_system`` schema of the
        # main app DB. All SQL in this module is unqualified, so the
        # search_path is what resolves it. Harmless against the legacy
        # standalone database too: Postgres silently skips schemas that
        # don't exist, and there the tables sit in ``public``.
        _pool = await asyncpg.create_pool(
            dsn=dsn,
            min_size=2,
            max_size=10,
            command_timeout=30,
            init=_register_codecs,
            server_settings={"search_path": "design_system,public"},
        )
        logger.info("design_system.pool.connected", min_size=2, max_size=10)
        return _pool


async def close_pool() -> None:
    """Tear the pool down. Safe to call when no pool exists."""
    global _pool
    if _pool is None:
        return
    logger.info("design_system.pool.closing")
    try:
        await _pool.close()
    finally:
        _pool = None


def pool_status() -> str:
    """Return a coarse, JSON-safe pool status string for health reporting."""
    if _pool is None:
        return "disconnected"
    if _pool._closed:  # type: ignore[attr-defined]
        return "closed"
    return "connected"
