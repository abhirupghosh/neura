"""asyncpg pool lifecycle for the agent-workbench Postgres schema.

Mirrors :mod:`neura.design_system.pool` so the two modules can run
side-by-side without sharing pool state. Two independent pools is fine:
they only point at the same Postgres instance today, but the indirection
lets ops split them onto distinct clusters tomorrow without touching
caller code.
"""

from __future__ import annotations

import asyncio
import json

import asyncpg
import structlog

from neura.agent_workbench.config import get_agent_workbench_settings

logger = structlog.get_logger(__name__)

_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()


class AgentWorkbenchNotConfiguredError(RuntimeError):
    """Raised when callers ask for the pool but no DSN is configured."""


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Install JSON codecs on every pool connection.

    asyncpg returns ``jsonb`` / ``json`` columns as raw text by default.
    Registering codecs at pool-init time guarantees every consumer sees
    Python-typed values (dicts/lists), and that writers' ``$N::jsonb``
    bindings serialise exactly once — preventing the double-encode
    that bit the design-system module on slice-b (see bug journal).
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

    Raises :class:`AgentWorkbenchNotConfiguredError` when neither
    ``AGENT_WORKBENCH_DATABASE_URL`` nor ``DESIGN_SYSTEM_DATABASE_URL``
    is set.
    """
    global _pool
    if _pool is not None:
        return _pool

    settings = get_agent_workbench_settings()
    dsn = settings.database_url
    if not dsn:
        raise AgentWorkbenchNotConfiguredError(
            "AGENT_WORKBENCH_DATABASE_URL is not configured "
            "(and DESIGN_SYSTEM_DATABASE_URL fallback is also unset). "
            "Set one of them to the asyncpg DSN of the Postgres "
            "hosting the ``agent_workbench`` schema."
        )

    async with _pool_lock:
        # Re-check under the lock to avoid a race between concurrent callers.
        if _pool is not None:
            return _pool
        logger.info("[agent_workbench.pool] connecting")
        # ``command_timeout=30`` — no single query in this module should
        # exceed 30s. MCP tools cap user input via bounded LIMIT values
        # so timeouts here mean the DB is misbehaving, not that the
        # caller asked for too much. /health uses a tighter 2s ping.
        _pool = await asyncpg.create_pool(
            dsn=dsn,
            min_size=2,
            max_size=10,
            command_timeout=30,
            init=_register_codecs,
        )
        logger.info("[agent_workbench.pool] connected", min_size=2, max_size=10)
        return _pool


async def close_pool() -> None:
    """Tear the pool down. Safe to call when no pool exists."""
    global _pool
    if _pool is None:
        return
    logger.info("[agent_workbench.pool] closing")
    try:
        await _pool.close()
    finally:
        _pool = None


async def pool_status() -> dict[str, str | int | None]:
    """Return a JSON-safe pool status snapshot for /health and /ready.

    Returns a dict (not a string) so the MCP layer can surface size /
    free-conns counters without re-implementing introspection. Async
    signature matches :mod:`design_system.pool` even though the body is
    synchronous — keeping the contract symmetric simplifies callers.
    """
    if _pool is None:
        return {"state": "disconnected", "size": None, "free": None}
    if _pool._closed:  # type: ignore[attr-defined]
        return {"state": "closed", "size": None, "free": None}
    return {
        "state": "connected",
        "size": _pool.get_size(),
        "free": _pool.get_idle_size(),
    }
