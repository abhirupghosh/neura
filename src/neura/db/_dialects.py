"""Shared dialect constants and detection helpers.

This module is the single source of truth for database URL scheme recognition.
It is imported by both `neura.config` (runtime dialect routing) and
`neura.db.migrations.env` (Alembic migration routing) so a new driver added
in one place is automatically picked up by the other.

Phase 0a Postgres cutover: see docs/designs/neura-postgres-cutover.md.
"""

from __future__ import annotations

from urllib.parse import urlparse

_MYSQL_SCHEMES: frozenset[str] = frozenset({"mysql", "mysql+pymysql", "mysql+aiomysql"})
_POSTGRES_SCHEMES: frozenset[str] = frozenset(
    {"postgres", "postgresql", "postgresql+asyncpg", "postgresql+psycopg", "postgresql+psycopg2"}
)


def detect_dialect_from_scheme(scheme: str) -> str | None:
    """Return ``'mysql'``, ``'postgres'``, or ``None`` for an unrecognised URL scheme."""
    if scheme in _MYSQL_SCHEMES:
        return "mysql"
    if scheme in _POSTGRES_SCHEMES:
        return "postgres"
    return None


def detect_dialect_from_url(url: str) -> str | None:
    """Return the dialect for ``url`` based on its scheme, or ``None`` if unrecognised."""
    if not url:
        return None
    return detect_dialect_from_scheme(urlparse(url).scheme)
