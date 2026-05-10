"""Alembic migration environment.

Supports two dialects:
- MySQL → sync engine + pymysql driver (legacy default).
- Postgres → async engine + asyncpg driver (Phase 0a cutover).
The dialect is selected from the URL scheme; see _get_database_url.
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig
from urllib.parse import parse_qs, quote, urlparse

from alembic import context

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


_MYSQL_SCHEMES = {"mysql", "mysql+pymysql", "mysql+aiomysql"}
_POSTGRES_SCHEMES = {
    "postgres",
    "postgresql",
    "postgresql+asyncpg",
    "postgresql+psycopg",
    "postgresql+psycopg2",
}


def _normalize_url(url: str) -> str:
    """Normalize a DB URL to the driver Alembic actually executes against.

    MySQL: any mysql variant → mysql+pymysql:// (sync execution).
    Postgres: any postgres variant → postgresql+asyncpg:// (async execution).
    """
    if not url:
        return url
    scheme = urlparse(url).scheme
    if scheme in _MYSQL_SCHEMES:
        rest = url.split("://", 1)[1]
        return f"mysql+pymysql://{rest}"
    if scheme in _POSTGRES_SCHEMES:
        rest = url.split("://", 1)[1]
        return f"postgresql+asyncpg://{rest}"
    return url


def _get_database_url(fallback_url: str = "") -> str:
    """Resolve the database URL from environment or a fallback.

    Priority: DATABASE_URL env → MYSQL_URL env → individual MYSQL_*/POSTGRES_*
    env vars → *fallback_url* (typically from alembic.ini).
    The returned URL is normalized to the sync (MySQL) or async (Postgres) driver
    Alembic uses for execution.
    """
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if not url:
        # Prefer Postgres if POSTGRES_HOST is explicitly set; otherwise MySQL.
        pg_host = os.environ.get("POSTGRES_HOST", "")
        if pg_host and not os.environ.get("MYSQL_HOST"):
            port = os.environ.get("POSTGRES_PORT", "5432")
            user = os.environ.get("POSTGRES_USER", "neura")
            password = os.environ.get("POSTGRES_PASSWORD", "")
            database = os.environ.get("POSTGRES_DATABASE", "neura")
            u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
            url = f"postgresql+asyncpg://{u}:{p}@{pg_host}:{port}/{d}"
        else:
            host = os.environ.get("MYSQL_HOST", "")
            if host:
                port = os.environ.get("MYSQL_PORT", "3306")
                user = os.environ.get("MYSQL_USER", "neura")
                password = os.environ.get("MYSQL_PASSWORD", "")
                database = os.environ.get("MYSQL_DATABASE", "neura")
                u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
                url = f"mysql+pymysql://{u}:{p}@{host}:{port}/{d}"
    if not url:
        url = fallback_url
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


def _run_migrations_online_mysql(url: str) -> None:
    from sqlalchemy import create_engine

    connectable = create_engine(url)
    with connectable.connect() as connection:
        _run_migrations_sync(connection)


def _resolve_postgres_ssl(url: str) -> str | None:
    """Resolve the asyncpg ``ssl`` connect-arg for *url*.

    Order: ``POSTGRES_SSL`` env → ``?ssl=`` / ``?sslmode=`` query string →
    auto (``"require"`` for non-localhost hosts, ``None`` otherwise). Mirrors
    :py:meth:`neura.config.Settings.postgres_ssl_mode` so the migration runner
    and the runtime pool agree even when invoked outside the FastAPI app.
    """
    explicit = os.environ.get("POSTGRES_SSL", "").strip()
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
    """Drop the query string from *url*.

    SQLAlchemy's asyncpg dialect doesn't translate ``?ssl=`` to a connect arg,
    so we pass it explicitly via ``connect_args`` and feed a clean URL to the
    engine factory.
    """
    return url.split("?", 1)[0] if "?" in url else url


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
    if _is_async_url(url):
        asyncio.run(_run_migrations_online_postgres(url))
    else:
        _run_migrations_online_mysql(url)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
