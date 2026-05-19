"""Shared Postgres URL scheme detection helpers."""

from __future__ import annotations

from urllib.parse import urlparse

_POSTGRES_SCHEMES: frozenset[str] = frozenset(
    {"postgres", "postgresql", "postgresql+asyncpg", "postgresql+psycopg", "postgresql+psycopg2"}
)


def detect_dialect_from_scheme(scheme: str) -> str | None:
    """Return ``'postgres'`` for supported Postgres URL schemes."""
    if scheme in _POSTGRES_SCHEMES:
        return "postgres"
    return None


def detect_dialect_from_url(url: str) -> str | None:
    """Return the dialect for ``url`` based on its scheme, or ``None`` if unrecognised."""
    if not url:
        return None
    return detect_dialect_from_scheme(urlparse(url).scheme)
