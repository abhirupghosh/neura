"""Alembic environment for the telemetry Timescale database (NEURA-646).

Mirrors the asyncpg-driven setup in :mod:`neura.db.migrations.env` but
reads ``TELEMETRY_DATABASE_URL`` instead of ``DATABASE_URL``. The
telemetry DB is a separate Postgres instance (TimescaleDB on Railway,
internal-only hostname ``neura-telemetry-db.railway.internal:5432``);
keeping a second Alembic tree means the two migration histories never
collide on a single ``alembic_version`` row.

Resolution order for the connection URL:

1. ``TELEMETRY_DATABASE_URL`` env var — single-DSN form, what production
   uses (set in Infisical under the ``prod`` environment).
2. ``TELEMETRY_POSTGRES_HOST`` + the matching ``TELEMETRY_POSTGRES_*``
   tuple — kept as an escape hatch for ops scripting, never set today.
3. The ``sqlalchemy.url`` line in ``alembic_telemetry.ini`` (intentionally
   empty by default — Alembic raises a clear error if no URL is found).

SSL handling mirrors the main env exactly: ``TELEMETRY_POSTGRES_SSL`` env
takes precedence, then ``?ssl=`` / ``?sslmode=`` query string on the
DSN, then auto-``require`` for non-localhost hosts. asyncpg ``ssl=`` is
passed via ``connect_args`` because SQLAlchemy's asyncpg dialect doesn't
translate the query-string aliases on its own.
"""

from __future__ import annotations

import asyncio
import logging
import os
from logging.config import fileConfig
from urllib.parse import parse_qs, quote, urlparse

from alembic import context

from neura.db._dialects import _POSTGRES_SCHEMES

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

logger = logging.getLogger(__name__)


def _normalize_url(url: str) -> str:
    """Normalize a DB URL to the driver Alembic actually executes against."""
    if not url:
        return url
    scheme = urlparse(url).scheme
    if scheme in _POSTGRES_SCHEMES:
        rest = url.split("://", 1)[1]
        return f"postgresql+asyncpg://{rest}"
    raise RuntimeError("Alembic TELEMETRY_DATABASE_URL must use a Postgres URL scheme")


def _build_postgres_url() -> str:
    host = os.environ.get("TELEMETRY_POSTGRES_HOST", "")
    if not host:
        return ""
    port = os.environ.get("TELEMETRY_POSTGRES_PORT", "5432")
    user = os.environ.get("TELEMETRY_POSTGRES_USER", "neura_telemetry")
    password = os.environ.get("TELEMETRY_POSTGRES_PASSWORD", "")
    database = os.environ.get("TELEMETRY_POSTGRES_DATABASE", "neura_telemetry")
    u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
    return f"postgresql+asyncpg://{u}:{p}@{host}:{port}/{d}"


def _get_database_url(fallback_url: str = "") -> str:
    """Resolve and normalize the Postgres database URL for the telemetry DB."""
    url = os.environ.get("TELEMETRY_DATABASE_URL") or ""
    if not url:
        url = _build_postgres_url()
    if not url:
        url = fallback_url
    if not url:
        raise RuntimeError(
            "No telemetry DB URL configured. Set TELEMETRY_DATABASE_URL "
            "(or the TELEMETRY_POSTGRES_* tuple) in the environment."
        )
    return _normalize_url(url)


def _is_async_url(url: str) -> bool:
    return urlparse(url).scheme == "postgresql+asyncpg"


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emits SQL without a live connection)."""
    url = _get_database_url(config.get_main_option("sqlalchemy.url", ""))
    context.configure(url=url, target_metadata=None, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def _run_migrations_sync(connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()


def _resolve_postgres_ssl(url: str) -> str | None:
    """Resolve the asyncpg ``ssl`` connect-arg for *url* (telemetry DB)."""
    explicit = os.environ.get("TELEMETRY_POSTGRES_SSL", "").strip()
    if explicit:
        return explicit
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    if "ssl" in query and query["ssl"]:
        return query["ssl"][0]
    if "sslmode" in query and query["sslmode"]:
        return query["sslmode"][0]
    if parsed.hostname and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        return "require"
    return None


def _strip_query(url: str) -> str:
    """Remove SSL-related query params from *url*, leaving all others intact."""
    if "?" not in url:
        return url
    base, qs = url.split("?", 1)
    remaining = "&".join(p for p in qs.split("&") if not p.startswith(("ssl=", "sslmode=")))
    return f"{base}?{remaining}" if remaining else base


async def _run_migrations_online_postgres(url: str) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    connect_args: dict[str, object] = {}
    ssl_mode = _resolve_postgres_ssl(url)
    if ssl_mode:
        connect_args["ssl"] = ssl_mode

    connectable = create_async_engine(_strip_query(url), connect_args=connect_args)
    async with connectable.connect() as connection:
        await connection.run_sync(_run_migrations_sync)
    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode against a live database connection."""
    url = _get_database_url(config.get_main_option("sqlalchemy.url", ""))
    if not _is_async_url(url):
        raise RuntimeError("Alembic requires a postgresql+asyncpg URL")
    asyncio.run(_run_migrations_online_postgres(url))


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
