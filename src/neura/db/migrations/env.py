"""Alembic migration environment."""

from __future__ import annotations

import os
from logging.config import fileConfig
from urllib.parse import quote

from alembic import context

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _get_database_url(fallback_url: str = "") -> str:
    """Resolve the database URL from environment or a fallback.

    Priority: DATABASE_URL env → MYSQL_URL env → individual MYSQL_* env vars
    → *fallback_url* (typically from alembic.ini).
    Converts ``mysql://`` scheme to ``mysql+pymysql://`` for sync Alembic execution.
    """
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL") or ""
    if not url:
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
    # Ensure we use pymysql driver (aiomysql is async-only)
    if url.startswith("mysql://"):
        url = "mysql+pymysql://" + url[len("mysql://"):]
    elif url.startswith("mysql+aiomysql://"):
        url = "mysql+pymysql://" + url[len("mysql+aiomysql://"):]
    return url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _get_database_url(config.get_main_option("sqlalchemy.url", ""))
    context.configure(url=url, target_metadata=None, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    from sqlalchemy import create_engine

    connectable = create_engine(
        _get_database_url(config.get_main_option("sqlalchemy.url", ""))
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
