"""asyncpg pool lifecycle for the ``agent_orchestrator`` schema.

The orchestrator schema lives in the main app Postgres (the one
``DATABASE_URL`` / Alembic point at), **not** in the design-system
database where the agent-workbench schema lives. They happen to share
the same Postgres instance on Railway today but they are two
different databases.

We mirror :mod:`neura.agent_workbench.pool` exactly — same JSON codec,
same lock pattern, same status shape — so callers can swap the import
without touching anything else. The DSN resolution differs:

1. ``AGENT_ORCHESTRATOR_DATABASE_URL`` (escape hatch for ops if we ever
   move the schema to its own cluster).
2. ``DATABASE_URL`` (default — the main app DB).
3. ``POSTGRES_HOST`` / ``POSTGRES_USER`` / … (the bag-of-parts variant
   used by the existing project repos, kept here for compatibility).

The DSN is coerced from SQLAlchemy's ``postgresql+asyncpg://…`` form to
plain ``postgresql://…`` so :func:`asyncpg.create_pool` accepts it.
"""

from __future__ import annotations

import asyncio
import json
import os

import asyncpg
import structlog

logger = structlog.get_logger(__name__)

_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()


class AgentOrchestratorNotConfiguredError(RuntimeError):
    """Raised when callers ask for the pool but no DSN is configured."""


def _resolve_dsn() -> str | None:
    """Pick the best DSN for the agent_orchestrator schema.

    Order: explicit override → ``DATABASE_URL`` → ``POSTGRES_*`` parts.
    Returns the asyncpg-shaped string, or ``None`` when nothing is set.
    """
    raw = os.environ.get("AGENT_ORCHESTRATOR_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if raw:
        return _coerce_to_asyncpg(raw)

    host = os.environ.get("POSTGRES_HOST")
    if host:
        user = os.environ.get("POSTGRES_USER", "")
        pw = os.environ.get("POSTGRES_PASSWORD", "")
        port = os.environ.get("POSTGRES_PORT", "5432")
        db = os.environ.get("POSTGRES_DATABASE", "")
        return f"postgresql://{user}:{pw}@{host}:{port}/{db}"

    return None


def _coerce_to_asyncpg(dsn: str) -> str:
    """Strip SQLAlchemy ``+asyncpg`` / ``+psycopg`` from the scheme.

    asyncpg's ``create_pool`` accepts only ``postgresql://`` and
    ``postgres://`` schemes. The rest of the app stores SQLAlchemy DSNs
    (with ``+asyncpg``) in ``DATABASE_URL`` because the ORM needs them.
    """
    if dsn.startswith("postgresql+asyncpg://"):
        return "postgresql://" + dsn[len("postgresql+asyncpg://") :]
    if dsn.startswith("postgresql+psycopg://"):
        return "postgresql://" + dsn[len("postgresql+psycopg://") :]
    if dsn.startswith("postgres+asyncpg://"):
        return "postgres://" + dsn[len("postgres+asyncpg://") :]
    return dsn


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Install JSON codecs on every pool connection.

    Matches :mod:`neura.agent_workbench.pool` — see that module for the
    historical bug this prevents.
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
    """Return (and lazily create) the module-scoped asyncpg pool."""
    global _pool
    if _pool is not None:
        return _pool

    dsn = _resolve_dsn()
    if not dsn:
        raise AgentOrchestratorNotConfiguredError(
            "Neither AGENT_ORCHESTRATOR_DATABASE_URL nor DATABASE_URL is set. "
            "The agent_orchestrator schema lives in the main app Postgres; "
            "the pool needs the same DSN Alembic uses."
        )

    async with _pool_lock:
        if _pool is not None:
            return _pool
        logger.info("[agent_orchestrator.pool] connecting")
        _pool = await asyncpg.create_pool(
            dsn=dsn,
            min_size=2,
            max_size=10,
            command_timeout=30,
            init=_register_codecs,
        )
        logger.info("[agent_orchestrator.pool] connected", min_size=2, max_size=10)
        return _pool


async def close_pool() -> None:
    """Tear the pool down. Safe to call when no pool exists."""
    global _pool
    if _pool is None:
        return
    logger.info("[agent_orchestrator.pool] closing")
    try:
        await _pool.close()
    finally:
        _pool = None


async def pool_status() -> dict[str, str | int | None]:
    """Return a JSON-safe pool status snapshot."""
    if _pool is None:
        return {"state": "disconnected", "size": None, "free": None}
    if _pool._closed:  # type: ignore[attr-defined]
        return {"state": "closed", "size": None, "free": None}
    return {
        "state": "connected",
        "size": _pool.get_size(),
        "free": _pool.get_idle_size(),
    }
