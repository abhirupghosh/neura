"""Alembic migration environment.

Supports two dialects:
- MySQL → sync engine + pymysql driver (legacy default).
- Postgres → async engine + asyncpg driver (Phase 0a cutover).
The dialect is selected from the URL scheme; see _get_database_url.
"""

from __future__ import annotations

import asyncio
import logging
import os
from logging.config import fileConfig
from urllib.parse import parse_qs, quote, urlparse

from alembic import context

from neura.db._dialects import _MYSQL_SCHEMES, _POSTGRES_SCHEMES

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

logger = logging.getLogger(__name__)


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


def _build_postgres_url() -> str:
    host = os.environ.get("POSTGRES_HOST", "")
    if not host:
        return ""
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "neura")
    password = os.environ.get("POSTGRES_PASSWORD", "")
    database = os.environ.get("POSTGRES_DATABASE", "neura")
    u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
    return f"postgresql+asyncpg://{u}:{p}@{host}:{port}/{d}"


def _build_mysql_url() -> str:
    host = os.environ.get("MYSQL_HOST", "")
    if not host:
        return ""
    port = os.environ.get("MYSQL_PORT", "3306")
    user = os.environ.get("MYSQL_USER", "neura")
    password = os.environ.get("MYSQL_PASSWORD", "")
    database = os.environ.get("MYSQL_DATABASE", "neura")
    u, p, d = quote(user, safe=""), quote(password, safe=""), quote(database, safe="")
    return f"mysql+pymysql://{u}:{p}@{host}:{port}/{d}"


def _get_database_url(fallback_url: str = "") -> str:
    """Resolve the database URL from environment or a fallback.

    Priority:
        1. Composite `DATABASE_URL` / `MYSQL_URL` env (scheme determines dialect).
        2. Explicit ``DATABASE_DIALECT`` env (``"mysql"`` or ``"postgres"``) +
           the matching ``MYSQL_*`` / ``POSTGRES_*`` vars. The dialect is
           authoritative — if the matching vars are missing this raises
           ``RuntimeError`` rather than silently routing to the other dialect
           (the whole point of the explicit setting is to override the
           heuristic, so a misconfiguration must fail loudly).
        3. Host-based inference: if ``MYSQL_HOST`` is set, use MySQL; otherwise
           if ``POSTGRES_HOST`` is set, use Postgres. (MySQL wins on tie so
           legacy deploys that have both vars exported keep their behaviour.)
        4. ``fallback_url`` (typically from ``alembic.ini``).

    Resolution-2 was added in response to a Greptile review on PR #66 — without
    it, a developer who sources the new ``.env.example`` (which exports
    ``POSTGRES_HOST=localhost``) in a MySQL deployment would have Alembic
    silently route to Postgres because Pydantic's ``MYSQL_HOST`` default does
    not propagate to ``os.environ``.

    The returned URL is normalized to the sync (MySQL) or async (Postgres)
    driver Alembic uses for execution.
    """
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if not url:
        explicit_dialect = os.environ.get("DATABASE_DIALECT", "").strip().lower()
        if explicit_dialect == "postgres":
            url = _build_postgres_url()
            if not url:
                raise RuntimeError(
                    "DATABASE_DIALECT=postgres but POSTGRES_HOST is unset. Set POSTGRES_HOST "
                    "(plus POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DATABASE) or unset "
                    "DATABASE_DIALECT to fall back to host-based inference."
                )
        elif explicit_dialect == "mysql":
            url = _build_mysql_url()
            if not url:
                raise RuntimeError(
                    "DATABASE_DIALECT=mysql but MYSQL_HOST is unset. Set MYSQL_HOST "
                    "(plus MYSQL_USER/MYSQL_PASSWORD/MYSQL_DATABASE) or unset "
                    "DATABASE_DIALECT to fall back to host-based inference."
                )
        else:
            # No explicit dialect — fall back to host-based inference.
            # Prefer MySQL when both hosts are set so legacy deployments that
            # also export POSTGRES_* during the cutover do not silently flip.
            mysql_url = _build_mysql_url()
            postgres_url = _build_postgres_url()
            if mysql_url and postgres_url:
                logger.warning(
                    "Both MYSQL_HOST and POSTGRES_HOST are set; defaulting Alembic "
                    "to MySQL. Set DATABASE_DIALECT=postgres or unset MYSQL_HOST to "
                    "target Postgres."
                )
            url = mysql_url or postgres_url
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
    """Remove SSL-related query params from *url*, leaving all others intact.

    SQLAlchemy's asyncpg dialect doesn't translate ``?ssl=`` / ``?sslmode=``
    to connect args, so we pass them explicitly via ``connect_args`` and feed
    a sanitised URL to the engine factory.  Other valid asyncpg options such
    as ``application_name`` or ``connect_timeout`` are preserved.
    """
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
    if _is_async_url(url):
        asyncio.run(_run_migrations_online_postgres(url))
    else:
        _run_migrations_online_mysql(url)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
